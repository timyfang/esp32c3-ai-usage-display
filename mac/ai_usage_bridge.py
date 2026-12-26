#!/usr/bin/env python3
"""
SD2 AI Usage bridge (macOS)

Reads AI plan usage from the CodexBar CLI and sends it over USB to the
SD2 ESP32-C3 desk cube running the "SD2 AI Usage" firmware.

    CodexBar CLI  ->  this script  ->  USB (/dev/cu.usbmodem…)  ->  cube

Only the Python 3 standard library is used (works with the python3 that
comes with Apple's Command Line Tools, 3.9+).

Common commands (run from the folder that holds this file):
    python3 ai_usage_bridge.py --check          # diagnose CodexBar + cube
    python3 ai_usage_bridge.py --demo           # show demo data on the cube
    python3 ai_usage_bridge.py                  # run (what the LaunchAgent does)
    python3 ai_usage_bridge.py --invert off     # change a display setting
    python3 ai_usage_bridge.py --providers claude,codex --save
    python3 ai_usage_bridge.py --screenshot shot.png   # save what the cube shows
"""

import argparse
import contextlib
import datetime as dt
import difflib
import errno
import fcntl
import glob
import json
import math
import os
import plistlib
import re
import select
import shlex
import shutil
import socket
import struct
import subprocess
import sys
import termios
import threading
import time
import tty
import zlib
from concurrent.futures import ThreadPoolExecutor

VERSION = "2.4.0"
BOARD_ID = "sd2-c3"
ESPRESSIF_VID = 0x303A
ESPRESSIF_USB_JTAG_PID = 0x1001
HARD_RESET_COOLDOWN_SECONDS = 60

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")
LAUNCH_LABEL = "com.sd2.ai-usage-bridge"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LAUNCH_LABEL}.plist")
DEFAULT_LOG_PATH = os.path.expanduser("~/Library/Logs/sd2-ai-usage.log")
CACHE_DIR = os.path.expanduser("~/Library/Caches/sd2-ai-usage")
IPC_SOCKET_PATH = os.path.join(CACHE_DIR, "bridge.sock")
CLAUDE_SETTINGS_PATH = os.path.expanduser("~/.claude/settings.json")
CLAUDE_HOOK_SCRIPT = os.path.join(HERE, "claude_hook.py")
LOG_MAX_BYTES = 512 * 1024  # 512 KB per file (SPEC-2 / A5)
LOG_BACKUP_COUNT = 2

UI_STYLES = ("classic", "dashboard", "dials", "big", "clock", "mix")
ROTATE_MODES = ("smart", "fixed")
PAGE_STYLES = ("classic", "dials", "big")  # layouts that show a single provider (SPEC-8.4)
DEFAULT_CONFIG = {
    "providers": ["claude"],
    "poll_seconds": 180,     # how often CodexBar is asked (it rate-limits; keep >= 120)
    "rotate_seconds": 10,    # page change between providers on the cube, 0 = off
    "rotate_mode": "smart",  # smart = busy services stay longer (SPEC-17, firmware 2.4.0+) / fixed
    "stale_grace_polls": 3,  # consecutive failures before showing error screen (SPEC-2 / A2)
    "sleep_with_mac": True,  # turn cube screen off when Mac locks / display sleeps (SPEC-6 / E1)
    "port": "auto",          # or e.g. "/dev/cu.usbmodem1101"
    "page_styles": {},       # per-provider layout, e.g. {"antigravity": "dials"} (firmware 2.1.0+)
    "reset_alert": True,     # popup when a quota used >= warn_pct resets (SPEC-9, firmware 2.2.0+)
    "display": {},           # invert / rotation / swap_rb / brightness / bl_active_high / night_start / night_end / warn_pct / crit_pct / alert_grace_min / idle_off_sec / style
}

# --- display strings (zh-TW) begin -----------------------------------------
# Everything in this block is shown on the cube. tools/make_fonts.py collects
# the CJK characters used here and in firmware/src/ui.cpp into the firmware
# fonts: after changing any text here, rerun it and reflash the firmware.

# CodexBar provider id -> (name on the cube, row titles for primary/secondary/tertiary)
PROVIDERS = {
    "claude": ("Claude", ["5 小時額度", "每週額度", "模型每週額度"]),
    "codex": ("ChatGPT", ["5 小時額度", "每週額度", "額外額度"]),
    "gemini": ("Gemini", ["Pro 每日額度", "Flash 每日額度", "Flash Lite 每日"]),
    "copilot": ("Copilot", ["進階請求", "Chat 對話", "額外額度"]),
    "cursor": ("Cursor", ["方案額度", "Auto 模式", "API 用量"]),
    "antigravity": ("Antigravity", ["Claude", "Gemini Pro", "Gemini Flash"]),
}

# Words in window titles reported by CodexBar (e.g. Antigravity's
# "Gemini 5-hour") and their translation on the cube.
WINDOW_WORDS = [
    ("5-hour", "5 小時"), ("session", "5 小時"), ("weekly", "每週"),
    ("daily", "每日"), ("monthly", "每月"),
]

MSG = {
    "timeout": "CodexBar 回應逾時",
    "cannot_run": "無法執行 CodexBar：%s",
    "exit": "CodexBar 結束碼 %d：%s",
    "no_output": "沒有輸出",
    "unexpected": "CodexBar 輸出格式不符",
    "error": "CodexBar 錯誤",
    "no_limits": "沒有回報任何額度",
    "no_live": "沒有即時用量資料",
    "not_found": "找不到 CodexBar",
    # SPEC-3 (A3): Traditional Chinese error summaries + actionable fix hints
    "err_claude_auth": "Claude 登入已過期",
    "hint_claude_auth": "請執行 claude auth login",
    "err_agy": "Antigravity 無法讀取",
    "hint_agy": "請安裝 agy 或執行 agy login",
    "err_copilot_auth": "Copilot 尚未授權",
    "hint_copilot_auth": "請執行 codexbar config login --provider copilot",
    "err_codex_auth": "ChatGPT 登入已過期",
    "hint_codex_auth": "請在 CodexBar 重新登入",
    "err_gemini_auth": "Gemini 尚未登入",
    "hint_gemini_auth": "請執行 gemini 完成登入",
    "err_network": "網路連線逾時",
    "hint_network": "請檢查網路，將自動重試",
    "hint_not_found": "請安裝 CodexBar CLI",
    "hint_default": "請在 CodexBar 重新登入",
    # SPEC-7 (C3): Claude Code alert titles (kept here so make_fonts.py bundles every glyph)
    "alert_perm": "Claude 需要許可",
    "alert_ask": "Claude 等你回覆",
    "alert_done": "Claude 任務完成",
    # SPEC-9: quota reset popup
    "reset_title": "{} 已重置",
    "reset_title_many": "額度已重置",
    "reset_one": "{} · 重置前 {}%",
    "reset_many": "重置前 {}",
    "reset_more": " 等",
}
# --- display strings (zh-TW) end -------------------------------------------

CODEXBAR_CANDIDATES = [
    "/opt/homebrew/bin/codexbar",
    "/usr/local/bin/codexbar",
    "/Applications/CodexBar.app/Contents/Helpers/CodexBarCLI",
    "~/Applications/CodexBar.app/Contents/Helpers/CodexBarCLI",
]

KEEPALIVE_SECONDS = 30   # lightweight ping every 30s so the cube knows the Mac is alive
FULL_SYNC_SECONDS = 600  # periodic safety resend of full usage frame even if unchanged
LOCK_CHECK_SECONDS = 2   # how often Mac lock / display sleep state is checked (SPEC-6 / E1)
SCAN_SECONDS = 5
CODEXBAR_TIMEOUT = 60
MAX_FRAME_BYTES = 4000   # firmware line buffer is 4096

_LOG_PATH = DEFAULT_LOG_PATH
_LOG_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Small helpers & log rotation (SPEC-2 / A5)
# ---------------------------------------------------------------------------
def rotate_log_if_needed(path=None, max_bytes=LOG_MAX_BYTES, backups=LOG_BACKUP_COUNT):
    """Rotates the log file when it exceeds max_bytes, keeping up to `backups` archives.
    Works safely even when LaunchAgent redirected stdout directly to `path`."""
    target = path or _LOG_PATH
    if not target or max_bytes <= 0:
        return False
    try:
        st = os.stat(target)
    except OSError:
        return False
    if st.st_size < max_bytes:
        return False

    # Check whether stdout (fd 1) points to this exact file (LaunchAgent StandardOutPath).
    stdout_same = False
    try:
        fd_st = os.fstat(sys.stdout.fileno())
        stdout_same = (fd_st.st_ino == st.st_ino and fd_st.st_dev == st.st_dev)
    except (OSError, ValueError, AttributeError):
        stdout_same = False

    # CLI commands and tests must not rename the live agent's output file.
    if path is None and not stdout_same:
        return False

    try:
        for i in range(backups, 0, -1):
            src = f"{target}.{i - 1}" if i > 1 else target
            dst = f"{target}.{i}"
            if i == 1:
                if stdout_same:
                    sys.stdout.flush()
                    shutil.copyfile(target, dst)
                    fd = sys.stdout.fileno()
                    os.ftruncate(fd, 0)
                    os.lseek(fd, 0, os.SEEK_SET)
                else:
                    os.replace(target, dst)
            elif os.path.exists(src):
                os.replace(src, dst)
        return True
    except OSError:
        return False


def log(msg):
    with _LOG_LOCK:
        rotate_log_if_needed()
        print("{}  {}".format(time.strftime("%Y-%m-%d %H:%M:%S"), msg), flush=True)


def ascii_only(s, limit):
    s = "" if s is None else str(s)
    s = s.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def clean_text(s, max_bytes):
    """Collapses whitespace and cuts to max_bytes of UTF-8 without splitting a character."""
    s = "" if s is None else str(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s.encode("utf-8")[:max_bytes].decode("utf-8", "ignore")


def zh_title(title):
    """Translates a CodexBar window title such as "Gemini 5-hour" -> "Gemini 5 小時"."""
    t = "" if title is None else str(title)
    for en, zh in WINDOW_WORDS:
        t = re.sub(re.escape(en), zh, t, flags=re.IGNORECASE)
    return t


def parse_iso(value):
    """ISO-8601 -> UTC epoch seconds (int), 0 if missing/invalid."""
    if not value or not isinstance(value, str):
        return 0
    s = value.strip().replace("Z", "+00:00")
    s = re.sub(r"\.(\d+)", "", s)  # drop fractional seconds (3.9 is picky)
    try:
        d = dt.datetime.fromisoformat(s)
    except ValueError:
        return 0
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp())


def local_tz_minutes():
    off = dt.datetime.now().astimezone().utcoffset()
    return int(off.total_seconds() // 60) if off else 0


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user = json.load(f)
            if isinstance(user, dict):
                cfg.update(user)
        except (OSError, ValueError) as e:
            log(f"無法讀取設定檔 {CONFIG_PATH}：{e}（改用預設值）")
    for key in ("display", "page_styles"):
        if not isinstance(cfg.get(key), dict):
            cfg[key] = {}
    if cfg.get("rotate_mode") not in ROTATE_MODES:
        cfg["rotate_mode"] = DEFAULT_CONFIG["rotate_mode"]
    return cfg


def save_config(cfg):
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)


def config_mtime():
    try:
        return os.path.getmtime(CONFIG_PATH)
    except OSError:
        return 0.0


# ---------------------------------------------------------------------------
# CodexBar
# ---------------------------------------------------------------------------
def find_codexbar():
    for c in CODEXBAR_CANDIDATES:
        p = os.path.expanduser(c)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which("codexbar")


def default_window_minutes(pid, index):
    if pid in ("claude", "codex", "antigravity"):
        return 300 if index == 0 else 10080
    if pid == "gemini":
        return 1440
    return 43200  # copilot / cursor: monthly


def compute_linear_pace(pct, reset_epoch, window_min, now_epoch=None):
    """Estimates linear pace (pd, pr, pe) when CodexBar omits `pace` (e.g. Antigravity)."""
    now = int(time.time()) if now_epoch is None else int(now_epoch)
    if not reset_epoch or not window_min or window_min <= 0 or pct <= 0.0:
        return None
    total_sec = int(window_min) * 60
    rem_sec = int(reset_epoch) - now
    if rem_sec <= 0 or rem_sec >= total_sec:
        return None
    elapsed_sec = total_sec - rem_sec
    if elapsed_sec < max(60, int(total_sec * 0.05)):
        return None  # too early in the window for a meaningful rate projection
    expected_pct = (elapsed_sec / float(total_sec)) * 100.0
    delta = max(-100, min(100, round(pct - expected_pct)))
    if pct >= 100.0:
        return {"pd": delta, "pr": True, "pe": 0}
    rate = pct / float(elapsed_sec)
    eta = round((100.0 - pct) / rate)
    runout = eta < rem_sec
    return {"pd": delta, "pr": runout, "pe": eta if runout else 0}


def parse_codexbar_pace(pace_obj):
    """Extracts compact (pd, pr, pe) from a CodexBar `pace.<window>` dict."""
    if not isinstance(pace_obj, dict):
        return None
    if "deltaPercent" not in pace_obj and "willLastToReset" not in pace_obj:
        return None
    try:
        delta = max(-100, min(100, round(float(pace_obj.get("deltaPercent") or 0))))
    except (TypeError, ValueError, OverflowError):
        delta = 0
    will_last = pace_obj.get("willLastToReset")
    runout = (will_last is False)
    try:
        eta = max(0, round(float(pace_obj.get("etaSeconds") or 0)))
    except (TypeError, ValueError, OverflowError):
        eta = 0
    return {"pd": delta, "pr": runout, "pe": eta if runout else 0}


def window_to_row(pid, label, w, index, pace_obj=None, now_epoch=None):
    if not isinstance(w, dict) or w.get("usageKnown") is False:
        return None
    value = w.get("usedPercent")
    if isinstance(value, bool):
        return None
    try:
        pct = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(pct) or pct < 0:
        return None
    win = w.get("windowMinutes")
    if not isinstance(win, int) or win <= 0:
        win = default_window_minutes(pid, index)
    pct_clamped = 100.0 if pct >= 100 else min(99.9, round(pct, 1))
    reset_ep = parse_iso(w.get("resetsAt"))
    row = {
        "label": clean_text(label, 47),
        "pct": pct_clamped,
        "reset": reset_ep,
        "win": win,
    }
    pace = parse_codexbar_pace(pace_obj)
    if pace is None:
        pace = compute_linear_pace(pct_clamped, reset_ep, win, now_epoch=now_epoch)
    if pace is not None:
        row.update(pace)
    return row


def translate_error(pid, raw_error, diagnostic=""):
    """Maps raw CodexBar error text to (Traditional Chinese summary, actionable fix hint)."""
    raw = (raw_error or "").strip()
    diag = (diagnostic or "").strip()
    combined = (raw + " " + diag).lower()

    if not raw:
        return "", ""
    if raw == MSG["not_found"]:
        return MSG["not_found"], MSG["hint_not_found"]
    if any(k in combined for k in (
        "timed out", "timeout", "network error", "could not connect",
        "connection refused", "offline", "dns", "temporarily unavailable",
        "回應逾時",
    )):
        return MSG["err_network"], MSG["hint_network"]

    if pid == "claude" and any(k in combined for k in (
        "cookie", "session key", "oauth", "refresh", "401", "unauthorized",
        "expired", "login", "auth", "credentials", "forbidden",
    )):
        return MSG["err_claude_auth"], MSG["hint_claude_auth"]

    if pid == "antigravity" and (
        raw == MSG["no_live"] or any(k in combined for k in ("agy", "offline", "login", "auth", "cli"))
    ):
        return MSG["err_agy"], MSG["hint_agy"]

    if pid == "copilot" and any(k in combined for k in (
        "no available fetch strategy", "401", "unauthorized", "token", "login", "auth", "expired",
    )):
        return MSG["err_copilot_auth"], MSG["hint_copilot_auth"]

    if pid == "codex" and any(k in combined for k in (
        "cookie", "oauth", "token", "401", "unauthorized", "expired", "login", "auth", "session",
    )):
        return MSG["err_codex_auth"], MSG["hint_codex_auth"]

    if pid == "gemini" and any(k in combined for k in (
        "gemini", "login", "auth", "401", "unauthorized", "token", "cli",
    )):
        return MSG["err_gemini_auth"], MSG["hint_gemini_auth"]

    return clean_text(raw, 120), MSG["hint_default"]


class ProviderCache:
    """Keeps last-known good data per provider and degrades gracefully during brief failures (A2)."""

    def __init__(self, grace_polls=3):
        self.grace_polls = max(1, int(grace_polls))
        self.last_good = {}
        self.fail_count = {}

    def apply(self, pid, entry):
        if not entry.get("error"):
            clean = json.loads(json.dumps(entry))
            clean["stale"] = False
            clean["hint"] = ""
            self.last_good[pid] = clean
            self.fail_count[pid] = 0
            return clean

        fails = self.fail_count.get(pid, 0) + 1
        self.fail_count[pid] = fails
        if pid in self.last_good and fails < self.grace_polls:
            cached = json.loads(json.dumps(self.last_good[pid]))
            cached["stale"] = True
            cached["error"] = ""
            cached["hint"] = ""
            log(f"  {pid:<11} 暫時失敗（{fails}/{self.grace_polls}），保留舊資料並變暗：{entry['error']}")
            return cached

        out = json.loads(json.dumps(entry))
        out["stale"] = False
        return out


def fetch_provider(codexbar, pid):
    """Runs `codexbar usage --provider <pid> --json` and returns one cube provider entry."""
    name, titles = PROVIDERS[pid]
    entry = {"name": name, "updated": 0, "error": "", "hint": "", "stale": False, "rows": []}
    try:
        proc = subprocess.run(
            [codexbar, "usage", "--provider", pid, "--json"],
            capture_output=True, timeout=CODEXBAR_TIMEOUT, check=False,
        )
    except subprocess.TimeoutExpired:
        entry["error"], entry["hint"] = translate_error(pid, MSG["timeout"])
        return entry
    except OSError as e:
        raw = clean_text(MSG["cannot_run"] % ascii_only(e, 90), 127)
        entry["error"], entry["hint"] = translate_error(pid, raw)
        return entry

    out = proc.stdout.decode("utf-8", "replace").strip()
    try:
        data = json.loads(out) if out else None
    except ValueError:
        data = None
    if data is None:
        err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raw = clean_text(MSG["exit"] % (
            proc.returncode, ascii_only(err[0], 90) if err else MSG["no_output"]), 127)
        entry["error"], entry["hint"] = translate_error(pid, raw)
        return entry

    items = data if isinstance(data, list) else [data]
    item = next((i for i in items if isinstance(i, dict) and i.get("provider") == pid), None)
    if item is None and len(items) == 1 and isinstance(items[0], dict) and "provider" not in items[0]:
        item = items[0]  # Some older CLI versions return one unlabelled record.
    if not isinstance(item, dict):
        entry["error"], entry["hint"] = translate_error(pid, MSG["unexpected"])
        return entry

    diag = clean_text(item.get("diagnostic") or "", 300)
    if item.get("error"):
        e = item["error"]
        msg = e.get("message") if isinstance(e, dict) else str(e)
        raw = ascii_only(msg, 120) or MSG["error"]
        entry["error"], entry["hint"] = translate_error(pid, raw, diag)
        return entry

    usage = item.get("usage")
    if not isinstance(usage, dict) or not isinstance(usage.get("extraRateWindows") or [], list):
        entry["error"], entry["hint"] = translate_error(pid, MSG["unexpected"])
        return entry
    pace_map = item.get("pace")
    if not isinstance(pace_map, dict):
        pace_map = {}
    rows = []
    windows = [x for x in usage.get("extraRateWindows") or [] if isinstance(x, dict)]
    # CodexBar's offline fallback reports 0 % with "usageKnown": false: not a real reading.
    extra = [x for x in windows if x.get("usageKnown") is not False]
    if pid == "antigravity" and windows:
        for i, x in enumerate(extra):
            r = window_to_row(pid, zh_title(x.get("title")) or titles[min(i, 2)],
                              x.get("window"), i)
            if r:
                rows.append(r)
    else:
        for i, key in enumerate(("primary", "secondary", "tertiary")):
            r = window_to_row(pid, titles[i], usage.get(key), i, pace_obj=pace_map.get(key))
            if r:
                rows.append(r)
    if not rows:
        raw = MSG["no_live"] if len(extra) < len(windows) else MSG["no_limits"]
        entry["error"], entry["hint"] = translate_error(pid, raw, diag)
        if diag:
            log(f"  {pid:<11} CodexBar：{diag}")
        return entry
    entry["rows"] = rows[:4]
    entry["updated"] = parse_iso(usage.get("updatedAt")) or int(time.time())
    return entry


def fetch_all(codexbar, providers, cache=None):
    """Reads every provider at the same time (SPEC-18). Results and log lines keep the given order."""
    def timed(pid):
        t0 = time.time()
        return fetch_provider(codexbar, pid), time.time() - t0

    with ThreadPoolExecutor(max_workers=max(1, len(providers)), thread_name_prefix="provider") as pool:
        readings = list(pool.map(timed, providers))
    result = []
    for pid, (e, seconds) in zip(providers, readings):
        if e["error"]:
            log(f"  {pid:<11} 錯誤：{e['error']}（{e.get('hint') or ''}）")
        else:
            summary = ", ".join("{} {:.0f}%".format(r["label"], r["pct"]) for r in e["rows"])
            log(f"  {pid:<11} {summary}  ({seconds:.1f}s)")
        if cache is not None:
            e = cache.apply(pid, e)
        result.append(e)
    return result


def demo_providers():
    """Four pages covering every layout: 3 rows, 2 rows, 4 rows (Antigravity) and 1-row ring."""
    now = int(time.time())
    c = PROVIDERS["claude"][1]
    g = PROVIDERS["codex"][1]
    p = PROVIDERS["copilot"][1]
    return [
        {"name": "Claude", "updated": now - 60, "error": "", "hint": "", "stale": False, "rows": [
            {"label": c[0], "pct": 37.0, "reset": now + 2 * 3600 + 13 * 60, "win": 300, "pd": -18, "pr": False, "pe": 0},
            {"label": c[1], "pct": 62.0, "reset": now + 3 * 86400 + 4 * 3600, "win": 10080, "pd": 8, "pr": True, "pe": 2 * 86400 + 5 * 3600},
            {"label": c[2], "pct": 91.0, "reset": now + 3 * 86400 + 4 * 3600, "win": 10080, "pd": 37, "pr": True, "pe": 9 * 3600 + 30 * 60},
        ]},
        {"name": "ChatGPT", "updated": now - 30, "error": "", "hint": "", "stale": False, "rows": [
            {"label": g[0], "pct": 12.0, "reset": now + 4 * 3600 + 5 * 60, "win": 300, "pd": -31, "pr": False, "pe": 0},
            {"label": g[1], "pct": 48.0, "reset": now + 5 * 86400, "win": 10080, "pd": -2, "pr": False, "pe": 0},
        ]},
        {"name": "Antigravity", "updated": now - 45, "error": "", "hint": "", "stale": False, "rows": [
            {"label": "Gemini 5 小時", "pct": 11.0, "reset": now + 4 * 3600 + 15 * 60, "win": 300, "pd": -4, "pr": False, "pe": 0},
            {"label": "Gemini 每週", "pct": 20.0, "reset": now + 5 * 86400 + 21 * 3600, "win": 10080, "pd": -2, "pr": False, "pe": 0},
            {"label": "Claude/GPT 5 小時", "pct": 9.0, "reset": now + 4 * 3600 + 58 * 60, "win": 300},
            {"label": "Claude/GPT 每週", "pct": 5.0, "reset": now + 6 * 86400 + 23 * 3600, "win": 10080},
        ]},
        {"name": "Copilot", "updated": now - 120, "error": "", "hint": "", "stale": False, "rows": [
            {"label": p[1], "pct": 23.0, "reset": now + 12 * 86400 + 6 * 3600, "win": 43200, "pd": -36, "pr": False, "pe": 0},
        ]},
    ]


def with_page_styles(providers, page_styles):
    """Adds the chosen layout to each provider entry; the input is left unchanged (SPEC-8.4)."""
    by_name = {PROVIDERS[pid][0]: style for pid, style in page_styles.items()
               if pid in PROVIDERS and style in PAGE_STYLES}
    return [dict(p, style=by_name[p["name"]]) if p["name"] in by_name else p
            for p in providers]


RESET_MIN_ADVANCE_SECONDS = 30 * 60  # a new window moves the reset time at least this far
RESET_MIN_DROP_PCT = 50              # without reset times, usage must fall this much
RESET_ALERT_TTL = 15
RESET_DETAIL_MAX_BYTES = 60          # firmware keeps 63 bytes of detail text
RESET_ALERT_MIN_FW = (2, 2, 0)


class ResetWatcher:
    """Remembers each provider's last valid rows and reports quotas that reset (SPEC-9)."""

    def __init__(self):
        self.last = {}

    def update(self, pid, entry, threshold):
        """Returns [(label, pct_before)] for rows of a valid entry that reset since the last one.
        Stale or failed readings are skipped and keep the previous baseline."""
        if entry.get("error") or entry.get("stale") or not entry.get("rows"):
            return []
        rows = {}
        for r in entry["rows"]:
            rows[r.get("label", "")] = (float(r.get("pct") or 0), int(r.get("reset") or 0))
        prev, self.last[pid] = self.last.get(pid), rows
        if prev is None:
            return []  # first reading after start: nothing to compare with
        found = []
        for label, (pct, reset) in rows.items():
            if label not in prev:
                continue
            old_pct, old_reset = prev[label]
            if old_pct < threshold:
                continue
            if old_reset and reset:
                fresh = reset - old_reset >= RESET_MIN_ADVANCE_SECONDS and pct < old_pct
            else:
                fresh = old_pct - pct >= RESET_MIN_DROP_PCT
            if fresh:
                found.append((label, old_pct))
        return found


def reset_threshold(cfg):
    """Usage a quota must have reached before its reset is worth a popup (warn_pct, else 80)."""
    return cfg.get("display", {}).get("warn_pct") or 80


def build_reset_alert(events):
    """[(provider_name, label, pct_before)] -> one popup frame for all of them (SPEC-9)."""
    names = []
    for name, _, _ in events:
        if name not in names:
            names.append(name)
    title = MSG["reset_title"].format(names[0]) if len(names) == 1 else MSG["reset_title_many"]
    if len(events) == 1:
        _, label, pct = events[0]
        detail = MSG["reset_one"].format(label, int(pct))
    else:
        items, shown = [], 0
        for i, (name, label, pct) in enumerate(events):
            item = "{}{} {}%".format(name + " " if len(names) > 1 else "", label, int(pct))
            trial = MSG["reset_many"].format(" / ".join(items + [item]))
            more = MSG["reset_more"] if i < len(events) - 1 else ""  # room for " 等" if others follow
            if items and len((trial + more).encode("utf-8")) > RESET_DETAIL_MAX_BYTES:
                break
            items.append(item)
            shown += 1
        detail = MSG["reset_many"].format(" / ".join(items))
        if shown < len(events):
            detail += MSG["reset_more"]
    return {"type": "alert", "kind": "reset", "title": title, "detail": detail,
            "ttl": RESET_ALERT_TTL}


def reset_alert_to_send(cfg, cube_fw, events):
    """The popup frame for these resets, or None when turned off or the firmware is too old."""
    if not events or not cfg.get("reset_alert", True) or cube_fw < RESET_ALERT_MIN_FW:
        return None
    return build_reset_alert(events)


def fw_version(text):
    """'2.1.0' -> (2, 1, 0); anything unreadable is (0,)."""
    try:
        return tuple(int(x) for x in str(text).split("."))
    except ValueError:
        return (0,)


def build_ping():
    return {
        "type": "ping",
        "now": int(time.time()),
        "tz": local_tz_minutes(),
    }


def frame_signature(providers, rotate_seconds, smart=False):
    """Canonical signature of payload content (excluding wall-clock `now`) for E4 diff check."""
    return json.dumps(
        {"rotate": int(rotate_seconds), "smart": bool(smart), "providers": providers[:6]},
        separators=(",", ":"),
        sort_keys=True,
        ensure_ascii=True,
    )


def build_frame(providers, rotate_seconds, smart=False):
    frame = {
        "type": "usage",
        "now": int(time.time()),
        "tz": local_tz_minutes(),
        "rotate": int(rotate_seconds),
        "smart": bool(smart),
        "providers": providers[:6],
    }
    text = json.dumps(frame, separators=(",", ":"), ensure_ascii=True)
    while len(text) > MAX_FRAME_BYTES and frame["providers"]:
        frame["providers"] = frame["providers"][:-1]
        text = json.dumps(frame, separators=(",", ":"), ensure_ascii=True)
    return frame


# ---------------------------------------------------------------------------
# macOS lock & display sleep detection (SPEC-6 / E1, standard library only)
# ---------------------------------------------------------------------------
def _parse_console_locked(plist_obj):
    if isinstance(plist_obj, dict):
        return bool(plist_obj.get("IOConsoleLocked", False))
    return False


def _parse_display_awake(pmset_text):
    """Parses `pmset -g powerstate IOMobileFramebufferShim` (or IODisplayWrangler).
    Returns True if any display is awake (or unknown/fail-open), False if all are state 0."""
    states = []
    for line in (pmset_text or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] in ("IOMobileFramebufferShim", "IODisplayWrangler"):
            try:
                states.append(int(parts[1]))
            except ValueError:
                pass
    if not states:
        return True
    return any(s > 0 for s in states)


def is_mac_locked_or_asleep():
    """Returns True when the Mac console is locked or all displays are powered off."""
    try:
        raw = subprocess.check_output(
            ["ioreg", "-n", "Root", "-d1", "-a"],
            stderr=subprocess.DEVNULL,
            timeout=3,
        )
        if _parse_console_locked(plistlib.loads(raw)):
            return True
    except (OSError, subprocess.SubprocessError, ValueError):
        pass

    for driver in ("IOMobileFramebufferShim", "IODisplayWrangler"):
        try:
            out = subprocess.check_output(
                ["pmset", "-g", "powerstate", driver],
                stderr=subprocess.DEVNULL,
                timeout=3,
            ).decode("utf-8", "replace")
            if driver in out:
                return not _parse_display_awake(out)
        except (OSError, subprocess.SubprocessError):
            continue
    return False


# ---------------------------------------------------------------------------
# Local IPC socket & Claude Code hook installer (SPEC-7 / C3)
# ---------------------------------------------------------------------------
CLAUDE_HOOK_EVENTS = (
    "PermissionRequest",
    "Notification",
    "Stop",
    "UserPromptSubmit",
    "PostToolUse",
)


def open_ipc_socket(socket_path=IPC_SOCKET_PATH):
    """Creates a local-user-only (0600) Unix domain socket for instant alert delivery."""
    try:
        os.makedirs(os.path.dirname(socket_path), mode=0o700, exist_ok=True)
        if os.path.exists(socket_path):
            os.unlink(socket_path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(socket_path)
        os.chmod(socket_path, 0o600)
        srv.listen(8)
        srv.setblocking(False)
        return srv
    except OSError as e:
        log(f"無法建立本地事件通道 {socket_path}：{e}（不影響用量更新）")
        return None


def drain_ipc_messages(srv):
    """Accepts pending connections on `srv` and returns valid alert message dicts."""
    msgs = []
    if srv is None:
        return msgs
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            break
        try:
            conn.settimeout(0.2)
            chunks = []
            total = 0
            while total < 4096:
                data = conn.recv(1024)
                if not data:
                    break
                chunks.append(data)
                total += len(data)
                if b"\n" in data:
                    break
            raw = b"".join(chunks).split(b"\n", 1)[0].strip()
            if raw.startswith(b"{"):
                obj = json.loads(raw.decode("utf-8", "replace"))
                if isinstance(obj, dict) and obj.get("type") == "alert":
                    msgs.append(obj)
        except (OSError, ValueError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
    return msgs


def _build_claude_hook_command(hook_script=CLAUDE_HOOK_SCRIPT):
    py = shutil.which("python3") or sys.executable or "/usr/bin/python3"
    return shlex.join([py, hook_script])


def _is_sd2_command(command, hook_script):
    if not isinstance(command, dict) or command.get("type") != "command":
        return False
    try:
        args = shlex.split(str(command.get("command", "")))
    except ValueError:
        return False
    return (len(args) == 2 and args[1] == hook_script
            and re.fullmatch(r"python3(?:\.\d+)?", os.path.basename(args[0])) is not None)


def merge_claude_hooks(settings, hook_script=CLAUDE_HOOK_SCRIPT, remove=False):
    """Returns a new settings dict with SD2 hooks cleanly added or removed."""
    if not isinstance(settings, dict):
        raise TypeError("Claude 設定不是 JSON 物件")
    out = json.loads(json.dumps(settings))
    hooks = out.get("hooks", {})
    if not isinstance(hooks, dict):
        raise TypeError("Claude hooks 格式不符")

    cmd = _build_claude_hook_command(hook_script)
    new_entry = {
        "hooks": [
            {"type": "command", "command": cmd, "timeout": 3}
        ]
    }
    for ev in CLAUDE_HOOK_EVENTS:
        entries = hooks.get(ev, [])
        if not isinstance(entries, list):
            raise TypeError(f"Claude hooks 的 {ev} 格式不符")
        existing = []
        for entry in entries:
            commands = entry.get("hooks") if isinstance(entry, dict) else None
            if isinstance(commands, list) and commands:
                kept = [h for h in commands if not _is_sd2_command(h, hook_script)]
                if not kept:
                    continue
                entry["hooks"] = kept
            existing.append(entry)
        if not remove:
            existing.append(json.loads(json.dumps(new_entry)))
        if existing:
            hooks[ev] = existing
        elif ev in hooks:
            del hooks[ev]

    if hooks:
        out["hooks"] = hooks
    elif "hooks" in out:
        del out["hooks"]
    return out


def cmd_claude_hooks(action, settings_path=CLAUDE_SETTINGS_PATH):
    """Preview, install, or uninstall SD2 hooks in ~/.claude/settings.json."""
    if os.path.exists(settings_path):
        with open(settings_path, "r", encoding="utf-8") as f:
            before_text = f.read()
        try:
            before_obj = json.loads(before_text) if before_text.strip() else {}
        except ValueError as e:
            print(f"無法解析 {settings_path}：{e}")
            return 1
    else:
        before_text = "{}\n"
        before_obj = {}

    remove = (action == "uninstall")
    try:
        after_obj = merge_claude_hooks(before_obj, remove=remove)
    except TypeError as e:
        print(f"{e}，未變更設定檔。")
        return 1
    if before_obj == after_obj:
        print("設定檔已經是目標狀態，無需變更。")
        return 0
    after_text = json.dumps(after_obj, indent=2, ensure_ascii=False) + "\n"

    diff = "".join(difflib.unified_diff(
        before_text.splitlines(keepends=True),
        after_text.splitlines(keepends=True),
        fromfile=settings_path + " (before)",
        tofile=settings_path + " (after)",
    ))
    if action == "preview":
        print(diff)
        return 0

    os.makedirs(os.path.dirname(settings_path), exist_ok=True)
    if os.path.exists(settings_path):
        backup = f"{settings_path}.sd2-backup-{dt.datetime.now():%Y%m%d-%H%M%S-%f}"
        with open(backup, "xb") as saved:
            os.fchmod(saved.fileno(), 0o600)
            saved.write(before_text.encode("utf-8"))
        print(f"已備份原設定檔至：{backup}")
    tmp = settings_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(after_text)
    os.replace(tmp, settings_path)
    print("已{} Claude Code hooks：{}".format("移除" if remove else "安裝", settings_path))
    return 0


def cmd_send_alert(cfg, kind, detail, ttl):
    """Sends a test alert to the running bridge socket (or directly to the cube if idle)."""
    if kind == "clear":
        msg = {"type": "alert", "clear": True}
    else:
        if ttl is None:
            ttl = RESET_ALERT_TTL if kind == "reset" else 30
        if kind == "reset":
            msg = build_reset_alert([("Claude", "5 小時額度", 92)])
            if detail:
                msg["detail"] = detail
            msg["ttl"] = max(3, min(300, int(ttl)))
        else:
            titles = {
                "perm": MSG["alert_perm"],
                "ask": MSG["alert_ask"],
                "done": MSG["alert_done"],
            }
            msg = {
                "type": "alert",
                "kind": kind,
                "title": titles[kind],
                "detail": detail or "sd2-ai-usage",
                "ttl": max(3, min(300, int(ttl))),
            }

    # Prefer the running bridge's IPC socket so we don't collide on the USB port.
    if os.path.exists(IPC_SOCKET_PATH):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(1.0)
            sock.connect(IPC_SOCKET_PATH)
            sock.sendall((json.dumps(msg, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii"))
            print(f"已透過背景程式送出提醒：{json.dumps(msg, ensure_ascii=False)}")
            return 0
        except OSError:
            pass
        finally:
            try:
                sock.close()
            except OSError:
                pass

    cube, info = connect(cfg.get("port"), quiet=True)
    if not cube:
        explain_connect_failure(info, cfg.get("port"))
        return 1
    try:
        cube.send(msg)
        ack = cube.wait_for("ack", 3.0)
        print("已直接送出提醒，方塊回覆：%s" % (json.dumps(ack) if ack else "（沒有回覆）"))
        return 0 if ack else 1
    finally:
        cube.close()


# ---------------------------------------------------------------------------
# USB serial (POSIX, no pyserial needed)
# ---------------------------------------------------------------------------
class PortBusy(Exception):
    pass


class Cube:
    def __init__(self, path):
        self.path = path
        self.fd = None
        self.buf = b""

    def open(self):
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except OSError as e:
            if e.errno == errno.EBUSY:
                raise PortBusy(self.path)
            raise
        try:
            fcntl.ioctl(fd, termios.TIOCEXCL)  # one writer at a time
        except (OSError, AttributeError):
            pass
        tty.setraw(fd)
        attrs = termios.tcgetattr(fd)
        attrs[2] |= termios.CLOCAL | termios.CREAD
        if hasattr(termios, "HUPCL"):
            attrs[2] &= ~termios.HUPCL  # avoid spurious DTR/RTS pulse on close
        attrs[4] = termios.B115200
        attrs[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, attrs)
        self.fd = fd
        self.buf = b""

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
        self.fd = None

    def send(self, obj):
        fd = self.fd
        if fd is None:
            raise OSError(errno.EBADF, "serial port closed")
        data = (json.dumps(obj, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")
        deadline = time.time() + 5
        while data:
            _, w, _ = select.select([], [fd], [], max(0.0, deadline - time.time()))
            if not w:
                raise OSError(errno.ETIMEDOUT, "write timeout")
            try:
                n = os.write(fd, data)
                if not n:
                    raise OSError(errno.EIO, "serial write returned zero")
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    continue
                raise
            data = data[n:]

    def read_messages(self, timeout):
        """Returns parsed JSON objects received within `timeout` seconds."""
        fd = self.fd
        if fd is None:
            raise OSError(errno.EBADF, "serial port closed")
        msgs = []
        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            r, _, _ = select.select([fd], [], [], max(0.0, remaining))
            if r:
                try:
                    chunk = os.read(fd, 4096)
                    if not chunk:
                        raise OSError(errno.EIO, "serial port disconnected")
                except OSError as e:
                    if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                        chunk = b""
                    else:
                        raise
                if chunk:
                    self.buf += chunk
                    while b"\n" in self.buf:
                        line, self.buf = self.buf.split(b"\n", 1)
                        line = line.strip()
                        if line.startswith(b"{"):
                            try:
                                msgs.append(json.loads(line.decode("utf-8", "replace")))
                            except ValueError:
                                pass
            if remaining <= 0:
                return msgs

    def wait_for(self, msg_type, timeout):
        deadline = time.time() + timeout
        probe_ack = msg_type == "ack"
        while time.time() < deadline:
            for m in self.read_messages(min(0.3, max(0.0, deadline - time.time()))):
                if m.get("type") == msg_type:
                    return m
            # macOS can hold a short USB reply until the next transfer. Prompt
            # it once without replaying a usage update or restarting an alert.
            if probe_ack and time.time() < deadline:
                self.send(build_ping())
                probe_ack = False
        return None


def candidate_ports(port_setting):
    if port_setting and port_setting != "auto":
        return [port_setting] if os.path.exists(port_setting) else []
    return sorted(glob.glob("/dev/cu.usbmodem*"))


def _extract_espressif_ports(plist_obj):
    """Walks an ioreg XML plist tree and returns callout devices under Espressif USB JTAG/serial."""
    found = []

    def walk(node, under_esp=False):
        if isinstance(node, dict):
            is_esp = under_esp or (
                node.get("idVendor") == ESPRESSIF_VID
                and node.get("idProduct") == ESPRESSIF_USB_JTAG_PID
            )
            if is_esp and isinstance(node.get("IOCalloutDevice"), str):
                found.append(node["IOCalloutDevice"])
            for v in node.values():
                walk(v, is_esp)
        elif isinstance(node, list):
            for item in node:
                walk(item, under_esp)

    walk(plist_obj)
    return found


def espressif_usb_ports():
    """Returns /dev/cu.* paths confirmed via IOKit to be Espressif ESP32-C3 USB JTAG/serial."""
    try:
        raw = subprocess.check_output(
            ["ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-a"],
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return _extract_espressif_ports(plistlib.loads(raw))
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def cmd_find_port():
    """Prints the cube's serial port for use in shell commands; fails unless exactly one fits."""
    ports = sorted(set(espressif_usb_ports()))
    if len(ports) == 1:
        print(ports[0])
        return 0
    if ports:
        lines = [f"找到 {len(ports)} 個 ESP32 裝置，無法判斷哪一個是方塊："]
        lines += ["  " + p for p in ports]
        lines.append("請先拔掉其他 ESP32 裝置，只留方塊。")
    else:
        lines = ["找不到方塊（ESP32-C3）的 USB 序列埠。"]
        others = candidate_ports("auto")
        if others:
            lines.append("  有其他 USB 序列裝置，但不是 ESP32-C3：" + "、".join(others))
        lines += ["  - 確認 USB 線能傳資料（不是只能充電的線）",
                  "  - 直接插在 Mac 上，不要經過 Hub，拔掉再插上"]
    print("\n".join(lines), file=sys.stderr)
    return 1


def pulse_normal_reset(path):
    """Pulses RTS (EN=LOW, DTR=HIGH -> normal flash boot, NOT bootloader) on a wedged ESP32-C3."""
    if not all(hasattr(termios, k) for k in ("TIOCMGET", "TIOCMSET", "TIOCM_DTR", "TIOCM_RTS")):
        return False
    fd = None
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            fcntl.ioctl(fd, termios.TIOCEXCL)
        except (OSError, AttributeError):
            pass
        buf = bytearray(struct.pack("I", 0))
        fcntl.ioctl(fd, termios.TIOCMGET, buf, True)
        status = struct.unpack("I", buf)[0]
        # Active-low modem lines: DTR clear = GPIO9 HIGH (normal boot), RTS set = EN LOW (reset)
        reset_bits = (status & ~termios.TIOCM_DTR) | termios.TIOCM_RTS
        fcntl.ioctl(fd, termios.TIOCMSET, struct.pack("I", reset_bits))
        time.sleep(0.2)
        run_bits = status & ~(termios.TIOCM_DTR | termios.TIOCM_RTS)
        fcntl.ioctl(fd, termios.TIOCMSET, struct.pack("I", run_bits))
        return True
    except OSError:
        return False
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def try_recover_unresponsive_cube(port_setting):
    """Resets an unresponsive Espressif USB-Serial-JTAG port if verified via VID/PID."""
    ports = candidate_ports(port_setting)
    if not ports:
        return False
    esp_ports = set(espressif_usb_ports())
    targets = [p for p in ports if p in esp_ports]
    if len(targets) != 1:
        # Other ESP boards can have the same VID/PID. Never reset them all.
        return False
    log(f"偵測到方塊無回應，嘗試透過 USB 重置 {targets[0]}…")
    recovered = pulse_normal_reset(targets[0])
    if recovered:
        time.sleep(1.5)
    return recovered


def connect(port_setting, quiet=False):
    """Finds the cube by asking every candidate port for a hello reply.
    Returns (Cube, hello) or (None, reason)."""
    ports = candidate_ports(port_setting)
    if not ports:
        return None, "no-port"
    reason = "no-reply"
    for p in ports:
        cube = Cube(p)
        try:
            cube.open()
        except PortBusy:
            reason = "busy"
            continue
        except OSError as e:
            if not quiet:
                log(f"無法開啟 {p}：{e}")
            continue
        try:
            time.sleep(0.2)
            cube.send({"type": "hello"})
            hello = cube.wait_for("hello", 3.0)
            if hello and hello.get("board") == BOARD_ID:
                return cube, hello
        except OSError:
            pass
        cube.close()
    return None, reason


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def explain_connect_failure(reason, port_setting):
    if reason == "no-port":
        print("找不到方塊的 USB 序列埠（/dev/cu.usbmodem*）。")
        print("  - 確認 USB 線是「資料線」而不是只能充電的線")
        print("  - 拔掉再插上，然後執行：ls /dev/cu.usbmodem*")
        if port_setting and port_setting != "auto":
            print(f"  - 設定檔指定的序列埠 {port_setting} 不存在，可把 config.json 的 port 改回 \"auto\"")
    elif reason == "busy":
        print("方塊正被另一個程式使用（多半是背景常駐程式）。")
        print("  先暫停背景程式：python3 ai_usage_bridge.py --agent-stop")
        print("  用完再啟動：    python3 ai_usage_bridge.py --agent-start")
    else:
        print("找到 USB 序列埠，但方塊沒有回應。")
        print("  - 方塊是否已燒錄「SD2 AI Usage」韌體？（原廠時鐘韌體不會回應）")
        print("  - 拔掉 USB 再插上後重試")


def cmd_check(cfg):
    ok = True
    print(f"SD2 AI Usage 檢查工具 v{VERSION}")
    print(f"Python {sys.version.split()[0]}  ({sys.executable})")
    print(f"設定檔：{CONFIG_PATH}")
    print("顯示的服務：{}".format(", ".join(cfg["providers"])))
    print()

    cb = find_codexbar()
    if not cb:
        ok = False
        print("[X] 找不到 CodexBar CLI。請安裝：brew install --cask steipete/tap/codexbar")
    else:
        print(f"[OK] CodexBar CLI：{cb}")
        for pid in cfg["providers"]:
            e = fetch_provider(cb, pid)
            if e["error"]:
                ok = False
                hint_s = ("（{}）".format(e["hint"])) if e.get("hint") else ""
                print(f"[X] {pid:<11} {e['error']}{hint_s}")
            else:
                rows = ", ".join("{} {:.0f}%".format(r["label"], r["pct"]) for r in e["rows"])
                print(f"[OK] {pid:<11} {rows}")
    print()

    ports = candidate_ports(cfg.get("port"))
    print("USB 序列埠：%s" % (", ".join(ports) if ports else "（沒有）"))
    cube, info = connect(cfg.get("port"), quiet=True)
    if cube:
        c = info.get("config", {})
        print("[OK] 方塊已連線：{}  韌體 {}  可用記憶體 {} bytes".format(cube.path, info.get("fw"), info.get("heap")))
        print(f"     顯示設定：{json.dumps(c)}")
        if "style" in c:
            print("     介面風格：{}  警示門檻：{}% / {}%  深睡關屏：{}s".format(c.get("style"), c.get("warn_pct"), c.get("crit_pct"), c.get("idle_off_sec")))
        if "alert_grace_min" in c:
            g = c.get("alert_grace_min")
            print("     快重置降級：{}  重置提醒：{}".format(
                "重置前 {} 分鐘降一級".format(g) if g else "關閉",
                "開啟" if cfg.get("reset_alert", True) else "關閉"))
        if "night_start" in c:
            print("     夜間關螢幕：{}{}".format(night_text(c),
                                       "（現在是關螢幕時段）" if info.get("screen_off") else ""))
        cube.close()
    else:
        ok = False
        print("[X] 方塊沒有連線")
        explain_connect_failure(info, cfg.get("port"))
    print()
    print("結果：%s" % ("全部正常" if ok else "有項目需要處理（看上面的 [X]）"))
    return 0 if ok else 1


def send_config(cube, changes, tries=3):
    """Applies display settings and returns what the cube reports ({} if it never answers).

    A command or its reply can get lost while the cube saves a change. Repeating the
    same settings is harmless: the cube only writes to flash when something differs."""
    got = {}
    for _ in range(tries):
        cube.send(dict({"type": "config"}, **changes))
        got = (cube.wait_for("config", 1.5) or {}).get("config") or got
        if got and all(got.get(k) == v for k, v in changes.items()):
            break
    return got


def cmd_display(cfg, changes):
    cfg["display"].update(changes)
    save_config(cfg)
    print("已存入設定：{}".format(json.dumps(cfg["display"])))
    if "night_start" in changes:
        print("夜間關螢幕：{}".format(night_text(cfg["display"])))
    cube, info = connect(cfg.get("port"), quiet=True)
    if cube:
        try:
            got = send_config(cube, changes)
            print("方塊已套用：{}".format(json.dumps(got) if got else "（沒有回覆）"))
            if "night_start" in changes and got and "night_start" not in got:
                print("注意：方塊的韌體 {} 還不支援夜間關螢幕，請先燒錄 1.2.0 以上的版本"
                      "（bash firmware/flash.sh）。設定已存好，燒完會自動套用。".format(info.get("fw")))
        finally:
            cube.close()
        return 0
    if info == "busy":
        print("背景程式正在使用方塊，它會在約 5 秒內自動套用新設定。")
        return 0
    print("方塊目前沒有連線，下次連線時會自動套用。")
    return 0


def cmd_once(cfg, demo):
    cube, info = connect(cfg.get("port"))
    if not cube:
        explain_connect_failure(info, cfg.get("port"))
        return 1
    try:
        if cfg["display"]:
            cube.send(dict({"type": "config"}, **cfg["display"]))
            cube.wait_for("config", 2.0)
        if demo:
            providers = demo_providers()
        else:
            cb = find_codexbar()
            if not cb:
                print("找不到 CodexBar CLI。")
                return 1
            providers = fetch_all(cb, cfg["providers"])
        providers = with_page_styles(providers, cfg["page_styles"])
        cube.send(build_frame(providers, cfg["rotate_seconds"], cfg["rotate_mode"] == "smart"))
        ack = cube.wait_for("ack", 3.0)
        print("已送出，方塊回覆：%s" % (json.dumps(ack) if ack else "（沒有回覆）"))
        return 0 if ack else 1
    finally:
        cube.close()


# ---------------------------------------------------------------------------
# Screenshots (firmware 1.1.0+): the cube streams its screen buffer over USB
# ---------------------------------------------------------------------------
SNAP_END = b'\n{"type":"snap_end"}\n'  # sent right after the last pixel (sendScreenshot in main.cpp)
SNAP_TRIES = 3


class DamagedSnap(RuntimeError):
    """The image arrived with bytes missing or added, so its rows would be shifted."""


def grab_screen(cube, timeout=15.0):
    """Returns (w, h, rgb565 big-endian bytes) of what the cube is showing.
    The USB driver can drop bytes when it stalls; such an image is taken again, never returned."""
    for attempt in range(1, SNAP_TRIES + 1):
        try:
            return _grab_screen_once(cube, timeout)
        except DamagedSnap as e:
            if attempt == SNAP_TRIES:
                raise RuntimeError(f"連續 {SNAP_TRIES} 次收到不完整的截圖（{e}），沒有存檔") from e
            print(f"截圖資料不完整（{e}），重拍第 {attempt + 1} 次…")


def _grab_screen_once(cube, timeout):
    cube.read_messages(0.3)  # drop anything still queued
    cube.buf = b""
    cube.send({"type": "snap"})
    deadline = time.time() + timeout
    header = None
    while header is None and time.time() < deadline:
        r, _, _ = select.select([cube.fd], [], [], 0.2)
        if r:
            try:
                cube.buf += os.read(cube.fd, 65536)
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                    raise
        while header is None and b"\n" in cube.buf:
            line, cube.buf = cube.buf.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"{"):
                continue
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if msg.get("type") == "snap":
                header = msg
            elif msg.get("type") == "error":
                raise RuntimeError("方塊回報錯誤：{}".format(msg.get("message")))
    if header is None:
        raise RuntimeError("方塊沒有回應截圖指令（需要韌體 1.1.0 以上）")
    size = int(header["bytes"])
    data = cube.buf
    last_progress = time.time()
    # The end marker, not the byte count, says the image is over: replies sent
    # after a shortened image would otherwise fill up the missing bytes.
    end = data.find(SNAP_END)
    while end < 0 and len(data) < size + len(SNAP_END) and time.time() < deadline:
        r, _, _ = select.select([cube.fd], [], [], 0.2)
        if r:
            try:
                chunk = os.read(cube.fd, 65536)
            except OSError as e:
                if e.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                    raise
                chunk = b""
            if chunk:
                seen = max(0, len(data) - len(SNAP_END))
                data += chunk
                end = data.find(SNAP_END, seen)
                last_progress = time.time()
        elif time.time() - last_progress > 0.5:
            # When the image ends on a full 64-byte USB packet, macOS holds that
            # packet until more data arrives: ask for a reply to push it out.
            cube.send({"type": "hello"})
            last_progress = time.time()
    if end != size:
        cube.buf = b""
        raise DamagedSnap("找不到結尾記號" if end < 0 else f"{end} / {size} bytes")
    cube.buf = data[end + len(SNAP_END):]
    return int(header["w"]), int(header["h"]), data[:size]


def write_png(path, w, h, rgb565, swap_rb=False, scale=2):
    """Writes an RGB565 frame as PNG (standard library only), scaled up `scale` times."""
    rows = []
    for y in range(h):
        line = bytearray()
        base = y * w * 2
        for x in range(w):
            v = (rgb565[base + 2 * x] << 8) | rgb565[base + 2 * x + 1]
            r, g, b = (v >> 11) & 0x1F, (v >> 5) & 0x3F, v & 0x1F
            if swap_rb:
                r, b = b, r
            px = bytes(((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)))
            line += px * scale
        rows.extend([b"\x00" + bytes(line)] * scale)

    def chunk(tag, payload):
        body = tag + payload
        return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w * scale, h * scale, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)


def agent_running():
    r = launchctl("print", f"gui/{os.getuid()}/{LAUNCH_LABEL}")
    return r.returncode == 0


def set_cube_style(cube, style):
    if send_config(cube, {"style": style}).get("style") != style:
        raise RuntimeError(f"方塊沒有切換到 {style} 版型")


@contextlib.contextmanager
def single_page_style(cube, style):
    """dashboard, clock and mix open on an overview: use classic meanwhile, then put it back."""
    if style is None or style in PAGE_STYLES:  # None: firmware older than 2.0.0
        yield
        return
    try:
        set_cube_style(cube, "classic")
        yield
    finally:
        set_cube_style(cube, style)


def cmd_screenshot(cfg, path, all_pages, demo, scale):
    paused = False
    cube, info = connect(cfg.get("port"), quiet=True)
    if not cube and info == "busy" and agent_running():
        print("暫停背景程式以便截圖…")
        cmd_agent("stop")
        paused = True
        time.sleep(1.0)
        cube, info = connect(cfg.get("port"), quiet=True)
    if not cube:
        explain_connect_failure(info, cfg.get("port"))
        if paused:
            cmd_agent("start")
        return 1

    swap_rb = bool((info.get("config") or {}).get("swap_rb"))
    saved = []
    try:
        if not all_pages:
            w, h, data = grab_screen(cube)
            write_png(path, w, h, data, swap_rb, scale)
            saved.append(path)
        else:
            if demo:
                providers = demo_providers()
            else:
                cb = find_codexbar()
                if not cb:
                    print("找不到 CodexBar CLI。")
                    return 1
                providers = fetch_all(cb, cfg["providers"])
            providers = with_page_styles(providers, cfg["page_styles"])
            stem, ext = os.path.splitext(path)
            with single_page_style(cube, (info.get("config") or {}).get("style")):
                for i, prov in enumerate(providers, 1):
                    cube.send(build_frame([prov], 0))  # one page, no rotation
                    cube.wait_for("ack", 3.0)
                    time.sleep(0.3)
                    w, h, data = grab_screen(cube)
                    out = f"{stem}-{i}{ext or '.png'}"
                    write_png(out, w, h, data, swap_rb, scale)
                    saved.append(out)
            # Put the full rotation back (the background program does this too).
            cube.send(build_frame(providers, cfg["rotate_seconds"], cfg["rotate_mode"] == "smart"))
            cube.wait_for("ack", 3.0)
    except (RuntimeError, OSError) as e:
        print(f"截圖失敗：{e}")
        return 1
    finally:
        cube.close()
        if paused:
            cmd_agent("start")
    for f in saved:
        print(f"已存檔：{os.path.abspath(f)}")
    return 0


def cmd_run(cfg, demo):
    rotate_log_if_needed()
    log("SD2 AI Usage bridge v{} 啟動（{}）".format(VERSION, "示範資料" if demo else
                                              "服務：" + ", ".join(cfg["providers"])))
    cube = None
    providers = None
    cache = ProviderCache(cfg.get("stale_grace_polls", 3))
    last_poll = 0.0
    last_send = 0.0
    last_full_send = 0.0
    last_sent_sig = None
    last_lock_check = 0.0
    mac_sleeping = False
    sent_screen_off = None
    last_scan = 0.0
    last_reason = None
    no_reply_streak = 0
    last_hard_reset = 0.0
    codexbar = None
    mtime = config_mtime()
    sent_display = None
    ipc_sock = open_ipc_socket()
    pending_alert = None
    resets = ResetWatcher()
    cube_fw = (0,)
    # Only this thread owns the serial port and cache. At most one batch
    # runs in the background, even if a provider takes longer than a poll.
    worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codexbar")
    poll = None
    requested = ()

    try:
        while True:
            now = time.time()
            try:
                # Drain any Claude Code hook alert immediately (SPEC-7 / C3).
                for al in drain_ipc_messages(ipc_sock):
                    pending_alert = al

                # Pick up config changes (e.g. `--invert off` while running).
                m = config_mtime()
                if m != mtime:
                    mtime = m
                    old_providers = cfg["providers"]
                    cfg = load_config()
                    if cfg["providers"] != old_providers:
                        providers = None
                        last_poll = 0.0
                    cache.grace_polls = max(1, int(cfg.get("stale_grace_polls", 3)))
                    log("設定檔已更新")
                    last_sent_sig = None

                if cube is None and now - last_scan >= SCAN_SECONDS:
                    last_scan = now
                    cube, info = connect(cfg.get("port"), quiet=True)
                    if cube:
                        log("已連線到方塊 {}（韌體 {}）".format(cube.path, info.get("fw")))
                        cube_fw = fw_version(info.get("fw"))
                        last_reason = None
                        no_reply_streak = 0
                        sent_display = None
                        last_send = 0.0
                        last_full_send = 0.0
                        last_sent_sig = None
                        sent_screen_off = None
                    else:
                        if info != last_reason:
                            last_reason = info
                            log({"no-port": "等待方塊插上 USB…",
                                 "busy": "方塊正被其他程式使用，稍後重試…",
                                 "no-reply": "找到序列埠但方塊沒有回應（韌體正確嗎？）"}.get(info, info))
                        if info == "no-reply":
                            no_reply_streak += 1
                            if no_reply_streak >= 2 and now - last_hard_reset >= HARD_RESET_COOLDOWN_SECONDS:
                                last_hard_reset = now
                                if try_recover_unresponsive_cube(cfg.get("port")):
                                    no_reply_streak = 0
                                    last_scan = 0.0  # retry connect right away
                        else:
                            no_reply_streak = 0

                if cube is not None:
                    for msg in cube.read_messages(0.0):
                        if msg.get("type") == "error":
                            log("方塊回報錯誤：{}".format(msg.get("message")))
                        elif msg.get("type") == "hello" and msg.get("board") == BOARD_ID:
                            # A reboot can leave the Mac's file descriptor open.
                            sent_display = sent_screen_off = last_sent_sig = None
                            last_send = last_lock_check = 0.0

                    if cfg["display"] and cfg["display"] != sent_display:
                        cube.send(dict({"type": "config"}, **cfg["display"]))
                        sent_display = dict(cfg["display"])
                        log(f"已套用顯示設定 {json.dumps(sent_display)}")

                    # SPEC-6 (E1): mirror Mac lock / display sleep state via RAM-only screen message.
                    if cfg.get("sleep_with_mac", True) and now - last_lock_check >= LOCK_CHECK_SECONDS:
                        last_lock_check = now
                        mac_sleeping = is_mac_locked_or_asleep()
                    elif not cfg.get("sleep_with_mac", True):
                        mac_sleeping = False

                    if mac_sleeping != sent_screen_off:
                        cube.send({"type": "screen", "off": mac_sleeping})
                        sent_screen_off = mac_sleeping
                        log("Mac {}，方塊螢幕{}".format(
                            "已鎖定／螢幕關閉" if mac_sleeping else "已喚醒",
                            "關閉" if mac_sleeping else "開啟",
                        ))

                    if pending_alert is not None:
                        cube.send(pending_alert)
                        log("已推送事件提醒：%s" % (
                            "清除" if pending_alert.get("clear") else pending_alert.get("title", "")
                        ))
                        pending_alert = None

                    poll_interval = max(60, int(cfg["poll_seconds"]))
                    if poll is not None and poll.done():
                        finished, poll = poll, None
                        result = finished.result()
                        if requested == tuple(cfg["providers"]):
                            providers = [cache.apply(pid, entry)
                                         for pid, entry in zip(requested, result)]
                            # SPEC-9: one popup for every quota that reset since the last reading.
                            events = []
                            for pid, entry in zip(requested, providers):
                                for label, pct in resets.update(pid, entry, reset_threshold(cfg)):
                                    events.append((entry["name"], label, pct))
                                    log("額度重置：{} {}（重置前 {:.0f}%）".format(entry["name"], label, pct))
                            frame = reset_alert_to_send(cfg, cube_fw, events)
                            if frame:
                                cube.send(frame)
                            elif events and cfg.get("reset_alert", True):
                                log("方塊韌體低於 2.2.0，沒有顯示重置提醒")
                            if now - last_poll >= poll_interval:
                                last_poll = now  # No immediate retries after lengthy timeouts.

                    if demo:
                        if providers is None or now - last_full_send >= KEEPALIVE_SECONDS:
                            providers = demo_providers()
                    elif poll is None and not mac_sleeping and now - last_poll >= poll_interval:
                        codexbar = codexbar or find_codexbar()
                        last_poll = now
                        if codexbar:
                            log("向 CodexBar 讀取用量…")
                            requested = tuple(cfg["providers"])
                            poll = worker.submit(fetch_all, codexbar, requested)
                        else:
                            log("找不到 CodexBar CLI（brew install --cask steipete/tap/codexbar）")
                            providers = [{"name": "CodexBar", "updated": 0, "rows": [],
                                          "error": MSG["not_found"], "hint": MSG["hint_not_found"],
                                          "stale": False}]

                    if providers:
                        pages = with_page_styles(providers, cfg["page_styles"])
                        smart = cfg["rotate_mode"] == "smart"
                        sig = frame_signature(pages, cfg["rotate_seconds"], smart)
                        need_full = (not mac_sleeping) and (
                            (sig != last_sent_sig) or (now - last_full_send >= FULL_SYNC_SECONDS)
                        )
                        if need_full:
                            cube.send(build_frame(pages, cfg["rotate_seconds"], smart))
                            last_sent_sig = sig
                            last_full_send = now
                            last_send = now
                    if now - last_send >= KEEPALIVE_SECONDS:
                        # Keep the clock and night mode current even during the first poll.
                        cube.send(build_ping())
                        last_send = now
            except OSError as e:
                if cube is not None:
                    log(f"與方塊的連線中斷（{e}），等待重新連線…")
                    cube.close()
                    cube = None
            if ipc_sock is not None:
                try:
                    select.select([ipc_sock], [], [], 1.0)
                except OSError:
                    time.sleep(1.0)
            else:
                time.sleep(1.0)
    finally:
        worker.shutdown(wait=False)
        if cube is not None:
            cube.close()
        if ipc_sock is not None:
            try:
                ipc_sock.close()
            except OSError:
                pass
            try:
                if os.path.exists(IPC_SOCKET_PATH):
                    os.unlink(IPC_SOCKET_PATH)
            except OSError:
                pass


def launchctl(*args):
    return subprocess.run(["launchctl"] + list(args), capture_output=True,
                          check=False)


def cmd_agent(action):
    if not os.path.exists(PLIST_PATH):
        print(f"背景程式尚未安裝（找不到 {PLIST_PATH}）。請先執行 install.sh。")
        return 1
    domain = f"gui/{os.getuid()}"
    if action == "stop":
        launchctl("bootout", domain, PLIST_PATH)
        print("背景程式已暫停。")
    else:
        launchctl("bootout", domain, PLIST_PATH)
        r = launchctl("bootstrap", domain, PLIST_PATH)
        if r.returncode != 0:
            print("啟動失敗：{}".format(r.stderr.decode("utf-8", "replace").strip()))
            return 1
        print("背景程式已啟動。")
    return 0


def night_range(v):
    """'23:00-07:00' -> (1380, 420); 'off' -> (0, 0). Minutes after local midnight."""
    v = v.strip().lower()
    if v in ("off", "0", "false", "no"):
        return (0, 0)
    # Accepts 23:00-07:00, 23-7 and 2300-0700; 24:00 means midnight.
    m = re.match(r"^(\d{1,2}):?(\d{2})?\s*-\s*(\d{1,2}):?(\d{2})?$", v)
    if not m:
        raise argparse.ArgumentTypeError("請用 HH:MM-HH:MM，例如 23:00-07:00，或 off")
    h1, m1, h2, m2 = int(m.group(1)), int(m.group(2) or 0), int(m.group(3)), int(m.group(4) or 0)
    h1 = 0 if (h1, m1) == (24, 0) else h1
    h2 = 0 if (h2, m2) == (24, 0) else h2
    if h1 > 23 or h2 > 23 or m1 > 59 or m2 > 59:
        raise argparse.ArgumentTypeError("時間超出範圍（00:00–23:59）")
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if start == end:
        raise argparse.ArgumentTypeError("關閉和開啟的時間不能相同")
    return (start, end)


def night_text(conf):
    s, e = int(conf.get("night_start") or 0), int(conf.get("night_end") or 0)
    if s == e:
        return "關閉"
    return f"每天 {s // 60:02d}:{s % 60:02d} 關螢幕，{e // 60:02d}:{e % 60:02d} 開啟"


def on_off(v):
    v = v.strip().lower()
    if v in ("on", "1", "true", "yes"):
        return True
    if v in ("off", "0", "false", "no"):
        return False
    raise argparse.ArgumentTypeError("請用 on 或 off")


def idle_off_val(v):
    v = v.strip().lower()
    if v in ("off", "0", "false", "no"):
        return 0
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError("請輸入秒數（60–3600）或 off")
    if n < 60 or n > 3600:
        raise argparse.ArgumentTypeError("範圍為 60–3600 秒，或 off")
    return n


def grace_minutes(v):
    v = v.strip().lower()
    if v in ("off", "0", "false", "no"):
        return 0
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError("請輸入分鐘數（1–120）或 off")
    if n < 1 or n > 120:
        raise argparse.ArgumentTypeError("範圍為 1–120 分鐘，或 off")
    return n


def pct_threshold(v):
    v = v.strip().lower()
    if v in ("off", "0", "false", "no"):
        return 0
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError("請輸入百分比（50–100）或 off")
    if n < 50 or n > 100:
        raise argparse.ArgumentTypeError("門檻範圍為 50–100，或 off")
    return n


def page_style(v):
    """`antigravity=dials` -> ("antigravity", "dials"); `=auto` follows --style again."""
    pid, _, style = v.strip().lower().partition("=")
    if pid not in PROVIDERS or style not in PAGE_STYLES + ("auto",):
        raise argparse.ArgumentTypeError(
            "格式為 服務=畫面，例如 antigravity=dials。服務：{}。畫面：{}、auto".format(
                "、".join(PROVIDERS), "、".join(PAGE_STYLES)))
    return pid, style


def cmd_page_style(cfg, choices):
    for pid, style in choices:
        if style == "auto":
            cfg["page_styles"].pop(pid, None)
        else:
            cfg["page_styles"][pid] = style
    save_config(cfg)
    print("已存入單頁畫面設定：{}".format(json.dumps(cfg["page_styles"])))
    print("背景程式會在幾秒內自動套用（方塊韌體需要 2.1.0 以上）。")
    return 0


def main():
    ap = argparse.ArgumentParser(description="SD2 AI Usage bridge：CodexBar -> USB -> SD2 方塊")
    ap.add_argument("--check", action="store_true", help="檢查 CodexBar 與方塊")
    ap.add_argument("--demo", action="store_true", help="送出示範資料（不需要 CodexBar）")
    ap.add_argument("--once", action="store_true", help="只送一次就結束")
    ap.add_argument("--providers", help="逗號分隔：" + ",".join(PROVIDERS))
    ap.add_argument("--rotate-seconds", type=int, help="多個服務時每頁停留秒數，0 = 不換頁")
    ap.add_argument("--rotate-mode", choices=ROTATE_MODES,
                    help="smart = 用量高的頁面停久一點、低的快速帶過（預設，韌體 2.4.0 起）；fixed = 每頁一樣久")
    ap.add_argument("--poll-seconds", type=int, help="多久向 CodexBar 讀一次（秒，最少 60）")
    ap.add_argument("--sleep-with-mac", type=on_off, metavar="on|off",
                    help="Mac 鎖定或關閉螢幕時同步關閉方塊螢幕（搭配 --save）")
    ap.add_argument("--port", help="指定序列埠，或 auto")
    ap.add_argument("--find-port", action="store_true",
                    help="只印出方塊的序列埠（剛好一個 ESP32-C3 時），給手動燒錄指令使用")
    ap.add_argument("--save", action="store_true", help="把 --providers/--rotate-seconds/--poll-seconds/--sleep-with-mac/--port 存進設定檔")
    ap.add_argument("--invert", type=on_off, metavar="on|off", help="顏色反相")
    ap.add_argument("--swap-rb", type=on_off, metavar="on|off", help="紅藍互換")
    ap.add_argument("--rotation", type=int, choices=[0, 1, 2, 3], help="畫面旋轉 0-3")
    ap.add_argument("--brightness", type=int, metavar="0-100", help="背光亮度 %%")
    ap.add_argument("--bl-active-high", type=on_off, metavar="on|off", help="背光極性（畫面全黑時才需要）")
    ap.add_argument("--night", type=night_range, metavar="HH:MM-HH:MM|off",
                    help="每天關螢幕的時段（當地時間），例如 23:00-07:00；off = 不關")
    ap.add_argument("--warn-pct", type=pct_threshold, metavar="50-99|off",
                    help="橘框警告門檻 %%（預設 80，off 關閉）")
    ap.add_argument("--crit-pct", type=pct_threshold, metavar="50-100|off",
                    help="紅框閃爍＋背光呼吸門檻 %%（預設 90，off 關閉）")
    ap.add_argument("--alert-grace", type=grace_minutes, metavar="MIN|off",
                    help="離重置幾分鐘內把警示降一級（預設 15，off 不降級；韌體 2.2.0 起）")
    ap.add_argument("--reset-alert", type=on_off, metavar="on|off",
                    help="用過警告門檻以上的額度重置時，在方塊上彈窗通知（預設 on）")
    ap.add_argument("--idle-off", type=idle_off_val, metavar="SECONDS|off",
                    help="Mac 斷訊多久後自動關方塊螢幕（預設 300 秒，off 關閉）")
    ap.add_argument("--style", choices=UI_STYLES,
                    help="介面呈現風格：" + " / ".join(UI_STYLES))
    ap.add_argument("--page-style", type=page_style, action="append", metavar="SERVICE=STYLE",
                    help="只改一個服務的畫面，例如 antigravity=dials（{}；auto 跟隨 --style）".format(
                        " / ".join(PAGE_STYLES)))
    ap.add_argument("--screenshot", metavar="FILE.png", help="把方塊目前的畫面存成 PNG")
    ap.add_argument("--all-pages", action="store_true",
                    help="搭配 --screenshot：每個服務各存一張（加 --demo 用示範資料）")
    ap.add_argument("--scale", type=int, default=2, choices=[1, 2, 3, 4],
                    help="搭配 --screenshot：放大倍數（預設 2）")
    ap.add_argument("--send-alert", choices=["perm", "ask", "done", "reset", "clear"],
                    help="測試推送事件彈窗（perm/ask/done/reset/clear）")
    ap.add_argument("--alert-detail", default="", help="搭配 --send-alert：副標文字（例如工具與專案名）")
    ap.add_argument("--alert-ttl", type=int, help="搭配 --send-alert：顯示秒數（預設 30，reset 為 15）")
    ap.add_argument("--preview-claude-hooks", action="store_true",
                    help="預覽 ~/.claude/settings.json 要加入的 hooks 差異（不寫入）")
    ap.add_argument("--install-claude-hooks", action="store_true",
                    help="備份並在 ~/.claude/settings.json 安裝 Claude Code hooks")
    ap.add_argument("--uninstall-claude-hooks", action="store_true",
                    help="從 ~/.claude/settings.json 移除 SD2 hooks")
    ap.add_argument("--agent-stop", action="store_true", help="暫停背景程式")
    ap.add_argument("--agent-start", action="store_true", help="啟動背景程式")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args()

    if args.find_port:
        return cmd_find_port()
    if args.preview_claude_hooks:
        return cmd_claude_hooks("preview")
    if args.install_claude_hooks:
        return cmd_claude_hooks("install")
    if args.uninstall_claude_hooks:
        return cmd_claude_hooks("uninstall")
    if args.agent_stop:
        return cmd_agent("stop")
    if args.agent_start:
        return cmd_agent("start")

    cfg = load_config()
    if args.providers:
        plist = [p.strip().lower() for p in args.providers.split(",") if p.strip()]
        bad = [p for p in plist if p not in PROVIDERS]
        if bad or not plist:
            print("不認得的服務：{}。可用：{}".format(", ".join(bad) or "(空白)", ", ".join(PROVIDERS)))
            return 2
        cfg["providers"] = plist
    if args.rotate_seconds is not None:
        cfg["rotate_seconds"] = max(0, args.rotate_seconds)
    if args.poll_seconds is not None:
        cfg["poll_seconds"] = max(60, args.poll_seconds)
    if args.sleep_with_mac is not None:
        cfg["sleep_with_mac"] = args.sleep_with_mac
    if args.port:
        cfg["port"] = args.port
    # Settings options in one command all apply together; none silently drops another.
    settings_only = False
    if args.save:
        save_config(cfg)
        print("已存入 {}：{}".format(CONFIG_PATH, json.dumps(
            {k: cfg[k] for k in ("providers", "rotate_seconds", "poll_seconds", "sleep_with_mac", "port")},
            ensure_ascii=False)))
        settings_only = True

    if args.page_style:
        cmd_page_style(cfg, args.page_style)
        settings_only = True

    if args.reset_alert is not None:
        cfg["reset_alert"] = args.reset_alert
        save_config(cfg)
        print("重置提醒：{}（背景程式會在幾秒內套用，方塊韌體需要 2.2.0 以上）".format(
            "開啟" if args.reset_alert else "關閉"))
        settings_only = True

    if args.rotate_mode is not None:
        cfg["rotate_mode"] = args.rotate_mode
        save_config(cfg)
        print("輪播方式：{}（背景程式會在幾秒內套用，方塊韌體需要 2.4.0 以上）".format(
            "依用量調整停留時間" if args.rotate_mode == "smart" else "每頁停留一樣久"))
        settings_only = True

    changes = {}
    if args.invert is not None:
        changes["invert"] = args.invert
    if args.swap_rb is not None:
        changes["swap_rb"] = args.swap_rb
    if args.rotation is not None:
        changes["rotation"] = args.rotation
    if args.brightness is not None:
        changes["brightness"] = max(0, min(100, args.brightness))
    if args.bl_active_high is not None:
        changes["bl_active_high"] = args.bl_active_high
    if args.night is not None:
        changes["night_start"], changes["night_end"] = args.night
    if args.warn_pct is not None:
        changes["warn_pct"] = min(99, args.warn_pct)
    if args.crit_pct is not None:
        changes["crit_pct"] = args.crit_pct
    if args.idle_off is not None:
        changes["idle_off_sec"] = args.idle_off
    if args.alert_grace is not None:
        changes["alert_grace_min"] = args.alert_grace
    if args.style is not None:
        changes["style"] = args.style
    if changes:
        return cmd_display(cfg, changes)
    if settings_only:
        return 0

    if args.send_alert:
        return cmd_send_alert(cfg, args.send_alert, args.alert_detail, args.alert_ttl)
    if args.screenshot:
        return cmd_screenshot(cfg, args.screenshot, args.all_pages, args.demo, args.scale)
    if args.check:
        return cmd_check(cfg)
    if args.once:
        return cmd_once(cfg, args.demo)
    try:
        cmd_run(cfg, args.demo)
    except KeyboardInterrupt:
        print()
        log("已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
