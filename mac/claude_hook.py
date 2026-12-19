"""Claude Code hook forwarder for SD2 AI Usage cube (SPEC-7 / C3).

Reads a Claude Code hook JSON event from stdin and sends a compact alert JSON
line to the running `ai_usage_bridge.py` over a local Unix domain socket.

Design guarantees:
- Standard library only.
- Strict 0.3s socket timeout; all errors are swallowed and exit code is always 0
  so this hook can NEVER slow down or break Claude Code.
- Never transmits prompts or conversation contents: only the event kind, tool
  name (if any), and workspace folder basename are forwarded.
"""

import json
import os
import re
import socket
import sys
import time
from contextlib import suppress

CACHE_DIR = os.path.expanduser("~/Library/Caches/sd2-ai-usage")
SOCKET_PATH = os.environ.get("SD2_BRIDGE_SOCKET") or os.path.join(CACHE_DIR, "bridge.sock")
SESSIONS_PATH = os.environ.get("SD2_SESSIONS_FILE") or os.path.join(CACHE_DIR, "claude_sessions.json")
try:
    DONE_MIN_SECONDS = float(os.environ.get("SD2_DONE_MIN_SEC", "30"))
except ValueError:
    DONE_MIN_SECONDS = 30.0
SOCKET_TIMEOUT = 0.3


def _safe_ascii(text, limit=48):
    s = "" if text is None else str(text)
    s = s.encode("ascii", "ignore").decode("ascii")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _project_name(payload):
    cwd = payload.get("cwd") or ""
    if not cwd:
        return ""
    return _safe_ascii(os.path.basename(os.path.normpath(cwd)), 32)


def _load_sessions(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_sessions(path, sessions, now=None):
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        # Prune entries older than 24h so the cache stays tiny.
        ref = time.time() if now is None else float(now)
        cutoff = ref - 86400
        pruned = {k: v for k, v in sessions.items() if isinstance(v, (int, float)) and v >= cutoff}
        tmp = f"{path}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(pruned, f)
        os.replace(tmp, path)
    except OSError:
        pass


def map_hook_event(payload, sessions_path=SESSIONS_PATH, min_done_sec=DONE_MIN_SECONDS, now=None):
    """Converts a Claude Code hook payload dict into an alert JSON dict, or None to ignore."""
    if not isinstance(payload, dict):
        return None
    now = time.time() if now is None else float(now)
    event = str(payload.get("hook_event_name") or "").strip()
    sid = str(payload.get("session_id") or "default")
    proj = _project_name(payload)

    if event == "UserPromptSubmit":
        sessions = _load_sessions(sessions_path)
        sessions[sid] = now
        _save_sessions(sessions_path, sessions, now=now)
        return {"type": "alert", "clear": True}

    if event == "PostToolUse":
        return {"type": "alert", "clear": True}

    if event == "PermissionRequest":
        tool = _safe_ascii(payload.get("tool_name") or "", 24)
        detail = " · ".join(x for x in (tool, proj) if x)
        return {
            "type": "alert",
            "kind": "perm",
            "title": "Claude 需要許可",
            "detail": detail,
            "ttl": 60,
        }

    if event == "Notification":
        ntype = str(payload.get("notification_type") or "").strip().lower()
        if ntype == "permission_prompt":
            return {
                "type": "alert",
                "kind": "perm",
                "title": "Claude 需要許可",
                "detail": proj,
                "ttl": 60,
            }
        if ntype in ("elicitation_dialog", "idle_prompt"):
            return {
                "type": "alert",
                "kind": "ask",
                "title": "Claude 等你回覆",
                "detail": proj,
                "ttl": 60,
            }
        return None

    if event == "Stop":
        sessions = _load_sessions(sessions_path)
        started = sessions.pop(sid, None)
        _save_sessions(sessions_path, sessions, now=now)
        if isinstance(started, (int, float)) and (now - started) >= min_done_sec:
            return {
                "type": "alert",
                "kind": "done",
                "title": "Claude 任務完成",
                "detail": proj,
                "ttl": 15,
            }
        return None

    return None


def send_to_bridge(msg, socket_path=SOCKET_PATH, timeout=SOCKET_TIMEOUT):
    """Best-effort one-shot send to the bridge Unix domain socket. Returns True on success."""
    if not msg or not socket_path or not os.path.exists(socket_path):
        return False
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(socket_path)
        data = (json.dumps(msg, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")
        sock.sendall(data)
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def main():
    # A failed notification must never interrupt the caller.
    with suppress(Exception):
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
        msg = map_hook_event(payload)
        if msg:
            send_to_bridge(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
