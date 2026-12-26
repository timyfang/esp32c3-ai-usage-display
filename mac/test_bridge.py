"""Unit tests for SD2 AI Usage Mac bridge (standard library only)."""

import contextlib
import io
import os
import socket
import struct
import sys
import tempfile
import termios
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import ai_usage_bridge as bridge


class TestSpec1UsbRecovery(unittest.TestCase):
    def test_delayed_ack_is_released_by_one_ping(self):
        cube = bridge.Cube("/mock")
        ack = {"type": "ack", "providers": 4}
        with mock.patch.object(cube, "send") as send, \
             mock.patch.object(cube, "read_messages", side_effect=[[], [ack, {"type": "pong"}]]):
            self.assertEqual(cube.wait_for("ack", 3), ack)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[0]["type"], "ping")

    def test_pong_alone_cannot_confirm_usage(self):
        cube = bridge.Cube("/mock")
        clock = [0.0]

        def read(timeout):
            clock[0] += timeout
            return [{"type": "pong"}]

        with mock.patch.object(cube, "send") as send, \
             mock.patch.object(cube, "read_messages", side_effect=read), \
             mock.patch.object(bridge.time, "time", side_effect=lambda: clock[0]):
            self.assertIsNone(cube.wait_for("ack", 1))
            self.assertEqual(clock[0], 1)
            send.assert_called_once()

    def test_no_probe_for_prompt_ack_or_unidentified_device(self):
        cube = bridge.Cube("/mock")
        with mock.patch.object(cube, "send") as send, \
             mock.patch.object(cube, "read_messages", side_effect=[
                 [{"type": "ack"}], [], [{"type": "hello"}],
             ]):
            self.assertEqual(cube.wait_for("ack", 3), {"type": "ack"})
            self.assertEqual(cube.wait_for("hello", 3), {"type": "hello"})
            send.assert_not_called()

    def test_auto_recovery_does_not_reset_multiple_boards(self):
        ports = ["/mock/A", "/mock/B"]
        with mock.patch.object(bridge, "candidate_ports", return_value=ports), \
             mock.patch.object(bridge, "espressif_usb_ports", return_value=ports), \
             mock.patch.object(bridge, "pulse_normal_reset") as pulse:
            self.assertFalse(bridge.try_recover_unresponsive_cube("auto"))
            pulse.assert_not_called()

    def test_closed_port_fails_as_disconnected(self):
        cube = bridge.Cube("/mock")
        with self.assertRaises(OSError):
            cube.send({"type": "ping"})
        with self.assertRaises(OSError):
            cube.read_messages(0)

    def test_extract_espressif_ports_filters_by_vid_pid(self):
        tree = [
            {
                "idVendor": 0x05AC,
                "idProduct": 0x1234,
                "IORegistryEntryChildren": [
                    {"IOCalloutDevice": "/dev/cu.usbmodem9999"},
                ],
            },
            {
                "idVendor": bridge.ESPRESSIF_VID,
                "idProduct": bridge.ESPRESSIF_USB_JTAG_PID,
                "IORegistryEntryChildren": [
                    {
                        "IORegistryEntryChildren": [
                            {"IOCalloutDevice": "/dev/cu.usbmodem112401"},
                        ]
                    }
                ],
            },
        ]
        self.assertEqual(bridge._extract_espressif_ports(tree), ["/dev/cu.usbmodem112401"])

    def test_pulse_normal_reset_sequence_never_enters_bootloader(self):
        calls = []

        def fake_ioctl(fd, req, arg=None, mutate=False):
            if req == termios.TIOCMGET:
                if not isinstance(arg, bytearray):
                    self.fail("TIOCMGET requires a mutable byte buffer")
                arg[:] = struct.pack("I", termios.TIOCM_DTR)
                return 0
            if req == termios.TIOCMSET:
                if not isinstance(arg, bytes):
                    self.fail("TIOCMSET requires packed modem flags")
                bits = struct.unpack("I", arg)[0]
                calls.append(bits)
                return 0
            return 0

        with mock.patch("os.open", return_value=42), \
             mock.patch("os.close") as m_close, \
             mock.patch("fcntl.ioctl", side_effect=fake_ioctl), \
             mock.patch("time.sleep"):
            ok = bridge.pulse_normal_reset("/dev/cu.usbmodem112401")

        self.assertTrue(ok)
        self.assertEqual(len(calls), 2)
        # Step 1: DTR must be LOW (0 = normal boot), RTS must be HIGH (1 = EN reset)
        self.assertEqual(calls[0] & termios.TIOCM_DTR, 0)
        self.assertNotEqual(calls[0] & termios.TIOCM_RTS, 0)
        # Step 2: both DTR and RTS cleared -> normal run
        self.assertEqual(calls[1] & (termios.TIOCM_DTR | termios.TIOCM_RTS), 0)
        m_close.assert_called_once_with(42)

    def test_try_recover_ignores_non_espressif_ports(self):
        with mock.patch.object(bridge, "candidate_ports", return_value=["/dev/cu.usbmodem9999"]), \
             mock.patch.object(bridge, "espressif_usb_ports", return_value=["/dev/cu.usbmodem112401"]), \
             mock.patch.object(bridge, "pulse_normal_reset") as m_reset:
            self.assertFalse(bridge.try_recover_unresponsive_cube("auto"))
            m_reset.assert_not_called()


class TestSpec2StaleDiffAndLogRotation(unittest.TestCase):
    def test_invalid_readings_do_not_become_zero_or_replace_last_good(self):
        import json

        def fetch(item):
            proc = mock.Mock(stdout=json.dumps([item]).encode())
            with mock.patch("subprocess.run", return_value=proc):
                return bridge.fetch_provider("/mock", "claude")

        cache = bridge.ProviderCache()
        good = fetch({"provider": "claude", "usage": {"primary": {"usedPercent": 37}}})
        cache.apply("claude", good)
        for pct in (None, False, "n/a", "nan", "inf", -1):
            bad = fetch({"provider": "claude", "usage": {"primary": {"usedPercent": pct}}})
            self.assertTrue(bad["error"], pct)
            self.assertFalse(bad["rows"])
        cached = cache.apply("claude", bad)
        self.assertTrue(cached["stale"])
        self.assertEqual(cached["rows"][0]["pct"], 37)
        for item in ({"provider": "codex", "usage": good},
                     {"provider": "claude", "usage": [{}]},
                     {"provider": "claude", "usage": {"extraRateWindows": 1}}):
            self.assertEqual(fetch(item)["error"], bridge.MSG["unexpected"])
        zero = fetch({"provider": "claude", "usage": {"primary": {"usedPercent": 0}}})
        self.assertEqual(zero["rows"][0]["pct"], 0.0)

    def test_unavailable_antigravity_does_not_fall_back_to_placeholder(self):
        import json
        item = {"provider": "antigravity", "usage": {
            "extraRateWindows": [{"usageKnown": False, "window": {"usedPercent": 0}}],
            "primary": {"usedPercent": 0},
        }}
        with mock.patch("subprocess.run", return_value=mock.Mock(stdout=json.dumps(item).encode())):
            entry = bridge.fetch_provider("/mock", "antigravity")
        self.assertTrue(entry["error"])
        self.assertFalse(entry["rows"])

    def test_cli_does_not_rotate_another_process_log(self):
        with tempfile.TemporaryDirectory() as td:
            logp = os.path.join(td, "agent.log")
            with open(logp, "wb") as agent, mock.patch.object(bridge, "_LOG_PATH", logp):
                agent.write(b"1234")
                agent.flush()
                self.assertFalse(bridge.rotate_log_if_needed(max_bytes=4))
                self.assertTrue(os.path.exists(logp))
                self.assertFalse(os.path.exists(logp + ".1"))

    def test_provider_cache_degrades_then_errors_then_recovers(self):
        cache = bridge.ProviderCache(grace_polls=3)
        good = {"name": "Claude", "updated": 1000, "error": "", "hint": "", "stale": False,
                "rows": [{"label": "5 小時額度", "pct": 25.0, "reset": 2000, "win": 300}]}
        fail = {"name": "Claude", "updated": 0, "error": "網路連線逾時", "hint": "請檢查網路，將自動重試",
                "stale": False, "rows": []}

        r0 = cache.apply("claude", good)
        self.assertFalse(r0["stale"])
        self.assertEqual(r0["rows"][0]["pct"], 25.0)

        # Fail 1 and 2 -> keep last good data with stale=True
        r1 = cache.apply("claude", fail)
        self.assertTrue(r1["stale"])
        self.assertEqual(r1["error"], "")
        self.assertEqual(r1["rows"][0]["pct"], 25.0)

        r2 = cache.apply("claude", fail)
        self.assertTrue(r2["stale"])
        self.assertEqual(r2["error"], "")

        # Fail 3 (>= grace_polls) -> expose real error + hint
        r3 = cache.apply("claude", fail)
        self.assertFalse(r3["stale"])
        self.assertEqual(r3["error"], "網路連線逾時")
        self.assertEqual(r3["hint"], "請檢查網路，將自動重試")

        # Next success clears fail_count and stale
        good2 = dict(good, updated=1300, rows=[{"label": "5 小時額度", "pct": 30.0, "reset": 2000, "win": 300}])
        r4 = cache.apply("claude", good2)
        self.assertFalse(r4["stale"])
        self.assertEqual(r4["rows"][0]["pct"], 30.0)
        self.assertEqual(cache.fail_count["claude"], 0)

    def test_provider_cache_errors_immediately_without_prior_good(self):
        cache = bridge.ProviderCache(grace_polls=3)
        fail = {"name": "Claude", "updated": 0, "error": "Claude 登入已過期",
                "hint": "請執行 claude auth login", "stale": False, "rows": []}
        r = cache.apply("claude", fail)
        self.assertFalse(r["stale"])
        self.assertEqual(r["error"], "Claude 登入已過期")

    def test_frame_signature_and_ping_format(self):
        p = [{"name": "Claude", "updated": 1000, "error": "", "hint": "", "stale": False, "rows": []}]
        s1 = bridge.frame_signature(p, 10)
        s2 = bridge.frame_signature(p, 10)
        s3 = bridge.frame_signature(p, 15)
        self.assertEqual(s1, s2)
        self.assertNotEqual(s1, s3)
        ping = bridge.build_ping()
        self.assertEqual(ping["type"], "ping")
        self.assertIn("now", ping)
        self.assertIn("tz", ping)

    def test_log_rotation_keeps_max_two_backups(self):
        with tempfile.TemporaryDirectory() as td:
            logp = os.path.join(td, "test.log")
            with open(logp, "wb") as f:
                f.write(b"a" * 2048)
            self.assertTrue(bridge.rotate_log_if_needed(logp, max_bytes=1024, backups=2))
            self.assertFalse(os.path.exists(logp))
            self.assertTrue(os.path.exists(logp + ".1"))

            with open(logp, "wb") as f:
                f.write(b"b" * 2048)
            self.assertTrue(bridge.rotate_log_if_needed(logp, max_bytes=1024, backups=2))
            self.assertTrue(os.path.exists(logp + ".1"))
            self.assertTrue(os.path.exists(logp + ".2"))

            with open(logp, "wb") as f:
                f.write(b"c" * 2048)
            self.assertTrue(bridge.rotate_log_if_needed(logp, max_bytes=1024, backups=2))
            self.assertFalse(os.path.exists(logp + ".3"))
            with open(logp + ".1", "rb") as f:
                self.assertEqual(f.read()[:1], b"c")
            with open(logp + ".2", "rb") as f:
                self.assertEqual(f.read()[:1], b"b")


class TestSpec3ErrorTranslation(unittest.TestCase):
    def test_all_six_error_categories_map_to_zh_and_actionable_hints(self):
        cases = [
            ("claude", "No Claude session key found in browser cookies.", "", "Claude 登入已過期", "claude auth login"),
            ("antigravity", bridge.MSG["no_live"], "agy not found", "Antigravity 無法讀取", "agy"),
            ("copilot", "No available fetch strategy", "", "Copilot 尚未授權", "codexbar config login --provider copilot"),
            ("codex", "Network error: The request timed out.", "", "網路連線逾時", "自動重試"),
            ("codex", "401 Unauthorized: token expired", "", "ChatGPT 登入已過期", "CodexBar"),
            ("claude", bridge.MSG["not_found"], "", "找不到 CodexBar", "CodexBar CLI"),
        ]
        for pid, raw, diag, exp_err, exp_hint_sub in cases:
            err, hint = bridge.translate_error(pid, raw, diag)
            self.assertEqual(err, exp_err, msg=f"pid={pid} raw={raw}")
            self.assertIn(exp_hint_sub, hint, msg=f"pid={pid} hint={hint}")


class TestSpec4PaceProjection(unittest.TestCase):
    def test_parse_codexbar_pace_reserve_and_runout(self):
        reserve = bridge.parse_codexbar_pace({
            "deltaPercent": -18,
            "expectedUsedPercent": 18,
            "willLastToReset": True,
        })
        self.assertEqual(reserve, {"pd": -18, "pr": False, "pe": 0})

        runout = bridge.parse_codexbar_pace({
            "deltaPercent": 3,
            "etaSeconds": 400428,
            "willLastToReset": False,
        })
        self.assertEqual(runout, {"pd": 3, "pr": True, "pe": 400428})

    def test_linear_pace_fallback_for_antigravity(self):
        # 50% elapsed in a 10080-min weekly window, 75% used -> +25% ahead, will run out
        now = 1_765_000_000
        win = 10080
        half = (win * 60) // 2
        p = bridge.compute_linear_pace(75.0, now + half, win, now_epoch=now)
        self.assertIsNotNone(p)
        self.assertEqual(p["pd"], 25)
        self.assertTrue(p["pr"])
        self.assertGreater(p["pe"], 0)
        self.assertLess(p["pe"], half)

        # 50% elapsed, 20% used -> -30% reserve, lasts to reset
        p2 = bridge.compute_linear_pace(20.0, now + half, win, now_epoch=now)
        self.assertEqual(p2, {"pd": -30, "pr": False, "pe": 0})

        # Too early in window (<5% elapsed) -> returns None
        p3 = bridge.compute_linear_pace(5.0, now + win * 60 - 120, win, now_epoch=now)
        self.assertIsNone(p3)


class TestSpec6MacLockAndDisplaySleep(unittest.TestCase):
    def test_parse_console_locked(self):
        self.assertFalse(bridge._parse_console_locked({"IOConsoleLocked": False}))
        self.assertTrue(bridge._parse_console_locked({"IOConsoleLocked": True}))
        self.assertFalse(bridge._parse_console_locked({}))

    def test_parse_display_awake_apple_silicon(self):
        awake_out = (
            "      Driver ID  Current State  Max State  Current State Description\n"
            "IOMobileFramebufferShim     1          1  USEABLE\n"
            "IOMobileFramebufferShim     0          1  OFF\n"
        )
        asleep_out = (
            "      Driver ID  Current State  Max State  Current State Description\n"
            "IOMobileFramebufferShim     0          1  OFF\n"
            "IOMobileFramebufferShim     0          1  OFF\n"
        )
        self.assertTrue(bridge._parse_display_awake(awake_out))
        self.assertFalse(bridge._parse_display_awake(asleep_out))
        self.assertTrue(bridge._parse_display_awake("Internal failure"))


class TestSpec7ClaudeHooksAndIpc(unittest.TestCase):
    def test_remove_only_this_script_in_mixed_group(self):
        script = "/test/my project/claude_hook.py"
        own = {"type": "command", "command": bridge._build_claude_hook_command(script)}
        other = {"type": "command", "command": "python3 /elsewhere/claude_hook.py"}
        extra = {"type": "command", "command": "echo keep"}
        settings = {"hooks": {"Stop": [{"matcher": "x", "hooks": [other, own, extra]}]}}
        removed = bridge.merge_claude_hooks(settings, script, remove=True)
        self.assertEqual(removed, {"hooks": {"Stop": [{"matcher": "x", "hooks": [other, extra]}]}})
        self.assertEqual(len(settings["hooks"]["Stop"][0]["hooks"]), 3)
        installed = bridge.merge_claude_hooks(removed, script)
        self.assertEqual(bridge.merge_claude_hooks(installed, script), installed)
        self.assertEqual(bridge.merge_claude_hooks(installed, script, remove=True), removed)

    def test_wrong_hook_schema_is_not_replaced(self):
        for settings in ([], {"hooks": []}, {"hooks": {"Stop": "unrecognised"}}):
            with self.assertRaises(TypeError):
                bridge.merge_claude_hooks(settings)

    def test_claude_hook_event_mapping_and_duration_filter(self):
        import claude_hook

        with tempfile.TemporaryDirectory() as td:
            sess = os.path.join(td, "sessions.json")
            # PermissionRequest -> perm alert with tool + project basename only
            m_perm = claude_hook.map_hook_event(
                {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "cwd": "/Users/a/proj/sd2-ai-usage"},
                sessions_path=sess,
            )
            self.assertEqual(m_perm["kind"], "perm")
            self.assertEqual(m_perm["title"], "Claude 需要許可")
            self.assertEqual(m_perm["detail"], "Bash · sd2-ai-usage")

            # Notification elicitation -> ask alert
            m_ask = claude_hook.map_hook_event(
                {"hook_event_name": "Notification", "notification_type": "elicitation_dialog", "cwd": "/tmp/demo"},
                sessions_path=sess,
            )
            self.assertEqual(m_ask["kind"], "ask")
            self.assertEqual(m_ask["title"], "Claude 等你回覆")

            # UserPromptSubmit clears alert and records start time
            m_start = claude_hook.map_hook_event(
                {"hook_event_name": "UserPromptSubmit", "session_id": "s1"},
                sessions_path=sess, now=1000.0,
            )
            self.assertEqual(m_start, {"type": "alert", "clear": True})

            # Short Stop (<30s) is ignored
            m_short = claude_hook.map_hook_event(
                {"hook_event_name": "Stop", "session_id": "s1", "cwd": "/tmp/demo"},
                sessions_path=sess, min_done_sec=30.0, now=1010.0,
            )
            self.assertIsNone(m_short)

            # Long Stop (>=30s) produces done alert
            claude_hook.map_hook_event(
                {"hook_event_name": "UserPromptSubmit", "session_id": "s2"},
                sessions_path=sess, now=2000.0,
            )
            m_long = claude_hook.map_hook_event(
                {"hook_event_name": "Stop", "session_id": "s2", "cwd": "/tmp/demo"},
                sessions_path=sess, min_done_sec=30.0, now=2045.0,
            )
            self.assertEqual(m_long["kind"], "done")
            self.assertEqual(m_long["title"], "Claude 任務完成")

    def test_claude_hook_fail_silent_when_bridge_stopped(self):
        import subprocess
        import time as _t

        t0 = _t.time()
        env = dict(os.environ, SD2_BRIDGE_SOCKET="/tmp/nonexistent-sd2-bridge-test.sock")
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, "claude_hook.py")],
            input='{"hook_event_name":"PermissionRequest","tool_name":"Bash"}',
            text=True, capture_output=True, env=env, timeout=2, check=False,
        )
        elapsed = _t.time() - t0
        self.assertEqual(proc.returncode, 0)
        self.assertLess(elapsed, 0.5)

    def test_ipc_socket_roundtrip_and_hook_merge_uninstall(self):
        import claude_hook

        with tempfile.TemporaryDirectory() as td:
            sock_path = os.path.join(td, "bridge.sock")
            srv = bridge.open_ipc_socket(sock_path)
            self.assertIsNotNone(srv)
            try:
                ok = claude_hook.send_to_bridge(
                    {"type": "alert", "kind": "perm", "title": "Claude 需要許可", "detail": "Bash", "ttl": 30},
                    socket_path=sock_path,
                )
                self.assertTrue(ok)
                msgs = bridge.drain_ipc_messages(srv)
                self.assertEqual(len(msgs), 1)
                self.assertEqual(msgs[0]["kind"], "perm")
            finally:
                srv.close()

        # Verify merge preserves existing keys & custom hooks and uninstall cleanly removes only SD2
        existing = {
            "theme": "dark",
            "hooks": {
                "Stop": [{"hooks": [{"type": "command", "command": "echo user-hook"}]}],
            },
        }
        installed = bridge.merge_claude_hooks(existing, hook_script="/path/claude_hook.py", remove=False)
        self.assertEqual(installed["theme"], "dark")
        self.assertEqual(len(installed["hooks"]["Stop"]), 2)
        self.assertEqual(len(installed["hooks"]["PermissionRequest"]), 1)

        removed = bridge.merge_claude_hooks(installed, hook_script="/path/claude_hook.py", remove=True)
        self.assertEqual(removed, existing)


class TestSpec8V2StylesAndFourRows(unittest.TestCase):
    def test_demo_has_four_providers_and_fits_frame_limit(self):
        import json

        provs = bridge.demo_providers()
        self.assertEqual(len(provs), 4)
        agy = next(p for p in provs if p["name"] == "Antigravity")
        self.assertEqual(len(agy["rows"]), 4)
        frame = bridge.build_frame(provs, 10)
        self.assertEqual(len(frame["providers"]), 4)
        raw = json.dumps(frame, separators=(",", ":"), ensure_ascii=True)
        self.assertLess(len(raw), bridge.MAX_FRAME_BYTES)

    def test_antigravity_keeps_all_four_windows(self):
        import json

        sample = [{
            "provider": "antigravity",
            "usage": {
                "updatedAt": "2026-12-18T15:34:14Z",
                "extraRateWindows": [
                    {"title": "Gemini 5-hour", "window": {"usedPercent": 10.7, "resetsAt": "2026-12-18T19:50:10Z", "windowMinutes": 300}},
                    {"title": "Gemini weekly", "window": {"usedPercent": 19.7, "resetsAt": "2026-12-24T13:15:13Z", "windowMinutes": 10080}},
                    {"title": "Claude/GPT 5-hour", "window": {"usedPercent": 9.3, "resetsAt": "2026-12-18T20:32:34Z", "windowMinutes": 300}},
                    {"title": "Claude/GPT weekly", "window": {"usedPercent": 4.6, "resetsAt": "2026-12-25T15:32:34Z", "windowMinutes": 10080}},
                ],
            },
        }]
        fake_proc = mock.Mock(returncode=0, stdout=json.dumps(sample).encode("utf-8"), stderr=b"")
        with mock.patch("subprocess.run", return_value=fake_proc):
            entry = bridge.fetch_provider("/opt/homebrew/bin/codexbar", "antigravity")
        self.assertEqual(entry["error"], "")
        self.assertEqual(len(entry["rows"]), 4)
        self.assertEqual(entry["rows"][3]["label"], "Claude/GPT 每週")

    def test_page_style_changes_only_the_chosen_provider(self):
        demo = bridge.demo_providers()
        pages = bridge.with_page_styles(demo, {"antigravity": "dials", "claude": "clock",
                                               "nope": "dials"})
        self.assertEqual({p["name"]: p.get("style") for p in pages},
                         {"Claude": None, "ChatGPT": None, "Antigravity": "dials",
                          "Copilot": None})
        self.assertFalse(any("style" in p for p in demo))
        # A new choice must change the signature, or the cube never hears about it.
        self.assertNotEqual(bridge.frame_signature(demo, 10), bridge.frame_signature(pages, 10))

    def test_page_style_argument(self):
        self.assertEqual(bridge.page_style("Antigravity=dials"), ("antigravity", "dials"))
        self.assertEqual(bridge.page_style("claude=auto"), ("claude", "auto"))
        for bad in ("antigravity", "antigravity=clock", "foo=dials", "=dials"):
            with self.assertRaises(bridge.argparse.ArgumentTypeError):
                bridge.page_style(bad)

    def test_page_style_is_saved_and_removed(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(bridge, "CONFIG_PATH", os.path.join(tmp, "config.json")), \
                mock.patch("builtins.print"):
            cfg = bridge.load_config()
            bridge.cmd_page_style(cfg, [("antigravity", "dials")])
            self.assertEqual(bridge.load_config()["page_styles"], {"antigravity": "dials"})
            bridge.cmd_page_style(cfg, [("antigravity", "auto")])
            self.assertEqual(bridge.load_config()["page_styles"], {})

    def _run_main(self, tmp, *argv):
        with mock.patch.object(bridge, "CONFIG_PATH", os.path.join(tmp, "config.json")), \
                mock.patch.object(bridge, "connect", return_value=(None, "no-port")) as conn, \
                mock.patch.object(bridge, "cmd_run") as run, \
                mock.patch.object(sys, "argv", ["ai_usage_bridge.py"] + list(argv)), \
                mock.patch("builtins.print"):
            rc = bridge.main()
            return rc, bridge.load_config(), conn, run

    def test_style_and_page_style_in_one_command_both_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, cfg, conn, run = self._run_main(tmp, "--style", "mix", "--page-style", "antigravity=dials")
            self.assertEqual(rc, 0)
            self.assertEqual(cfg["display"].get("style"), "mix")
            self.assertEqual(cfg["page_styles"], {"antigravity": "dials"})
            conn.assert_called_once()  # display change still pushed to the cube
            run.assert_not_called()

    def test_save_with_display_option_applies_both(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, cfg, _, run = self._run_main(tmp, "--rotate-seconds", "12", "--save", "--style", "dashboard")
            self.assertEqual(rc, 0)
            self.assertEqual(cfg["rotate_seconds"], 12)
            self.assertEqual(cfg["display"].get("style"), "dashboard")
            run.assert_not_called()

    def test_settings_only_commands_do_not_start_the_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            for argv in (("--page-style", "copilot=big"), ("--providers", "claude", "--save")):
                rc, _, conn, run = self._run_main(tmp, *argv)
                self.assertEqual(rc, 0)
                conn.assert_not_called()
                run.assert_not_called()

    def test_all_six_styles_registered(self):
        self.assertEqual(set(bridge.UI_STYLES), {"classic", "dashboard", "dials", "big", "clock", "mix"})


class TestSpec9ResetAlert(unittest.TestCase):
    T = 1_800_000_000

    def entry(self, *rows, **extra):
        e = {"name": "Claude", "error": "", "stale": False,
             "rows": [{"label": l, "pct": p, "reset": r} for l, p, r in rows]}
        e.update(extra)
        return e

    def watch(self, before, after, threshold=80):
        w = bridge.ResetWatcher()
        self.assertEqual(w.update("claude", before, threshold), [])  # first reading: no baseline
        return w.update("claude", after, threshold)

    def test_new_window_after_high_usage_is_reported(self):
        T = self.T
        self.assertEqual(self.watch(self.entry(("5 小時額度", 92, T + 600)),
                                    self.entry(("5 小時額度", 3, T + 600 + 5 * 3600))),
                         [("5 小時額度", 92.0)])

    def test_below_threshold_or_same_window_is_not_reported(self):
        T = self.T
        self.assertEqual(self.watch(self.entry(("每週額度", 70, T)),
                                    self.entry(("每週額度", 0, T + 7 * 86400))), [])
        self.assertEqual(self.watch(self.entry(("每週額度", 92, T)),
                                    self.entry(("每週額度", 90, T))), [])
        # Reset time only drifted a few minutes: same window, even if usage fell.
        self.assertEqual(self.watch(self.entry(("每週額度", 92, T)),
                                    self.entry(("每週額度", 40, T + 600))), [])
        self.assertEqual(self.watch(self.entry(("每週額度", 85, T)),
                                    self.entry(("每週額度", 30, T)), threshold=90), [])

    def test_unknown_reset_time_needs_a_large_drop(self):
        self.assertEqual(self.watch(self.entry(("G 5 小時", 92, 0)), self.entry(("G 5 小時", 10, 0))),
                         [("G 5 小時", 92.0)])
        self.assertEqual(self.watch(self.entry(("G 5 小時", 92, 0)), self.entry(("G 5 小時", 60, 0))), [])

    def test_stale_and_errors_keep_the_baseline(self):
        T = self.T
        w = bridge.ResetWatcher()
        w.update("claude", self.entry(("5 小時額度", 92, T)), 80)
        self.assertEqual(w.update("claude", self.entry(("5 小時額度", 3, T + 18000), stale=True), 80), [])
        self.assertEqual(w.update("claude", self.entry(error="登入過期"), 80), [])
        self.assertEqual(w.update("claude", self.entry(("5 小時額度", 3, T + 18000)), 80),
                         [("5 小時額度", 92.0)])

    def test_threshold_follows_warn_pct(self):
        self.assertEqual(bridge.reset_threshold({"display": {"warn_pct": 70}}), 70)
        self.assertEqual(bridge.reset_threshold({"display": {"warn_pct": 0}}), 80)
        self.assertEqual(bridge.reset_threshold({"display": {}}), 80)

    def test_popup_text(self):
        one = bridge.build_reset_alert([("Claude", "5 小時額度", 92.4)])
        self.assertEqual(one, {"type": "alert", "kind": "reset", "title": "Claude 已重置",
                               "detail": "5 小時額度 · 重置前 92%", "ttl": 15})
        same = bridge.build_reset_alert([("Antigravity", "Gemini 5 小時", 92), ("Antigravity", "Claude/GPT 5 小時", 85)])
        self.assertEqual(same["title"], "Antigravity 已重置")
        self.assertEqual(same["detail"], "重置前 Gemini 5 小時 92% / Claude/GPT 5 小時 85%")
        many = bridge.build_reset_alert([("Claude", "5 小時額度", 92), ("ChatGPT", "每週額度", 88),
                                         ("Antigravity", "Claude/GPT 5 小時", 85)])
        self.assertEqual(many["title"], "額度已重置")
        self.assertEqual(many["detail"], "重置前 Claude 5 小時額度 92% 等")
        # The last item needs no room for " 等": two short items both fit.
        two = bridge.build_reset_alert([("Claude", "5 小時額度", 92), ("ChatGPT", "每週", 88)])
        self.assertEqual(two["detail"], "重置前 Claude 5 小時額度 92% / ChatGPT 每週 88%")
        three = bridge.build_reset_alert([("Claude", "每週", 92), ("ChatGPT", "每週", 88),
                                          ("Copilot", "Chat 對話", 81)])
        self.assertEqual(three["detail"], "重置前 Claude 每週 92% / ChatGPT 每週 88% 等")
        for frame in (one, same, many, two, three):
            self.assertLessEqual(len(frame["detail"].encode("utf-8")), 63)
            self.assertLessEqual(len(frame["title"].encode("utf-8")), 47)

    def test_send_only_when_on_and_firmware_supports_it(self):
        ev = [("Claude", "5 小時額度", 92)]
        self.assertIsNotNone(bridge.reset_alert_to_send({"reset_alert": True}, (2, 2, 0), ev))
        self.assertIsNone(bridge.reset_alert_to_send({"reset_alert": False}, (2, 2, 0), ev))
        self.assertIsNone(bridge.reset_alert_to_send({}, bridge.fw_version("2.1.0"), ev))
        self.assertIsNone(bridge.reset_alert_to_send({}, (2, 2, 0), []))
        self.assertEqual(bridge.fw_version("2.10.1"), (2, 10, 1))
        self.assertEqual(bridge.fw_version(None), (0,))

    def test_popup_glyphs_are_in_the_firmware_font(self):
        # make_fonts.py bundles characters from the bridge display block and ui.cpp only.
        import re
        root = os.path.dirname(HERE)
        with open(os.path.join(root, "firmware", "src", "ui.cpp"), encoding="utf-8") as f:
            have = set(f.read())
        with open(os.path.join(HERE, "ai_usage_bridge.py"), encoding="utf-8") as f:
            block = re.search(r"display strings \(zh-TW\) begin.*?display strings \(zh-TW\) end",
                              f.read(), re.S).group(0)
        have |= set(block)
        frame = bridge.build_reset_alert([("Claude", "5 小時額度", 92), ("ChatGPT", "每週額度", 88)])
        missing = {c for c in frame["title"] + frame["detail"] if ord(c) > 0x7E and c not in have}
        self.assertEqual(missing, set())

    def test_new_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            TestSpec8V2StylesAndFourRows._run_main(self, tmp, "--alert-grace", "30")
            rc, cfg, conn, run = TestSpec8V2StylesAndFourRows._run_main(self, tmp, "--reset-alert", "off")
            self.assertEqual(rc, 0)
            self.assertEqual(cfg["display"]["alert_grace_min"], 30)
            self.assertFalse(cfg["reset_alert"])
            conn.assert_not_called()
            run.assert_not_called()
            rc, cfg, _, _ = TestSpec8V2StylesAndFourRows._run_main(self, tmp, "--alert-grace", "off")
            self.assertEqual(cfg["display"]["alert_grace_min"], 0)
        self.assertEqual(bridge.grace_minutes("15"), 15)
        for bad in ("0x", "121", "-1"):
            with self.assertRaises(Exception):
                bridge.grace_minutes(bad)


class FakeSnapDevice:
    """A cube on a socket pair: loses `losses[i]` bytes in the middle of image i."""

    IMAGE = b"".join(bytes([y % 200 + 40]) * 480 for y in range(240))  # each row has its own value

    def __init__(self, losses):
        self.losses = list(losses)
        self.snaps = 0
        self.device_end, self.mac_end = socket.socketpair()
        self.mac_end.setblocking(False)
        self.cube = bridge.Cube("/mock")
        self.cube.fd = self.mac_end.fileno()
        self.cube.buf = b""
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        buf = b""
        try:
            while True:
                chunk = self.device_end.recv(4096)
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if b'"snap"' in line:
                        lost = self.losses[min(self.snaps, len(self.losses) - 1)]
                        self.snaps += 1
                        self.device_end.sendall(b'{"type":"snap","w":240,"h":240,"format":"rgb565be","bytes":115200}\n'
                                    + self.IMAGE[:48000] + self.IMAGE[48000 + lost:]
                                    + b'\n{"type":"snap_end"}\n')
                    elif b'"hello"' in line:
                        self.device_end.sendall(b'{"type":"hello","fw":"2.2.0","pad":"' + b"x" * 380 + b'"}\n')
        except OSError:
            pass  # closed by the test

    def close(self):
        self.mac_end.close()
        self.thread.join(2)
        self.device_end.close()


class TestSpec11Screenshots(unittest.TestCase):
    def device(self, *losses):
        dev = FakeSnapDevice(losses)
        self.addCleanup(dev.close)
        return dev

    def test_any_lost_bytes_are_detected(self):
        for lost in (0, 1, 20, 64, 256, 400, 480, 4000):
            with self.subTest(lost=lost):
                dev = self.device(lost)
                if lost == 0:
                    self.assertEqual(bridge._grab_screen_once(dev.cube, 5), (240, 240, dev.IMAGE))
                else:
                    with self.assertRaises(bridge.DamagedSnap):
                        bridge._grab_screen_once(dev.cube, 5)

    def _screenshot(self, dev, path):
        out = io.StringIO()
        with mock.patch.object(bridge, "connect", return_value=(dev.cube, {"config": {}})), \
             mock.patch.object(dev.cube, "close"), contextlib.redirect_stdout(out):
            rc = bridge.cmd_screenshot({"port": "auto"}, path, False, False, 1)
        return rc, out.getvalue()

    def test_second_good_image_is_saved(self):
        dev = self.device(20, 0)
        with tempfile.TemporaryDirectory() as tmp:
            got, want = os.path.join(tmp, "got.png"), os.path.join(tmp, "want.png")
            rc, out = self._screenshot(dev, got)
            bridge.write_png(want, 240, 240, dev.IMAGE, scale=1)
            self.assertEqual((rc, dev.snaps), (0, 2))
            self.assertIn("重拍第 2 次", out)
            with open(got, "rb") as a, open(want, "rb") as b:
                self.assertEqual(a.read(), b.read())

    def test_three_bad_images_save_nothing(self):
        dev = self.device(20)
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = self._screenshot(dev, os.path.join(tmp, "bad.png"))
            self.assertNotEqual(rc, 0)
            self.assertEqual(dev.snaps, 3)
            self.assertEqual(os.listdir(tmp), [])
            self.assertIn("截圖失敗", out)


class FakePagesCube:
    """Shows the page the firmware would: dashboard, clock and mix start with an overview."""

    def __init__(self, style, obeys=True, lose=None):
        self.style, self.obeys, self.sent, self.shown = style, obeys, [], []
        self.lose, self.configs = lose, 0  # lose every other config "command" or "reply"

    def send(self, msg):
        self.sent.append(msg)
        if msg["type"] == "config":
            self.configs += 1
            if self.obeys and not (self.lose == "command" and self.configs % 2):
                self.style = msg["style"]

    def wait_for(self, msg_type, timeout):
        if msg_type == "config" and self.lose and self.configs % 2:
            return None
        return {"type": msg_type, "config": {"style": self.style}}

    def close(self):
        pass

    def grab(self, cube):
        overview = self.style in ("dashboard", "clock", "mix")
        page = self.sent[-1]["providers"][0]
        self.shown.append("overview" if overview else (page["name"], page.get("style", self.style)))
        return 1, 1, b"\0\0"


class TestAllPagesScreenshot(unittest.TestCase):
    CFG = {"port": "auto", "page_styles": {"antigravity": "dials"}, "rotate_seconds": 10, "rotate_mode": "smart"}

    def _run(self, cube, grab=None, info=None):
        info = {"config": {"style": cube.style}} if info is None else info
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), \
             mock.patch.object(bridge, "connect", return_value=(cube, info)), \
             mock.patch.object(bridge, "grab_screen", side_effect=grab or cube.grab), \
             mock.patch.object(bridge.time, "sleep"):
            rc = bridge.cmd_screenshot(self.CFG, os.path.join(tmp, "a.png"), True, True, 1)
            return rc, sorted(os.listdir(tmp)), out.getvalue()

    def test_every_style_captures_each_service_page(self):
        for style in bridge.UI_STYLES:
            with self.subTest(style=style):
                cube = FakePagesCube(style)
                rc, files, _ = self._run(cube)
                self.assertEqual((rc, files), (0, ["a-1.png", "a-2.png", "a-3.png", "a-4.png"]))
                own = "classic" if style in ("dashboard", "clock", "mix") else style
                self.assertEqual(cube.shown, [("Claude", own), ("ChatGPT", own),
                                              ("Antigravity", "dials"), ("Copilot", own)])
                self.assertEqual(cube.style, style)  # put back
                self.assertEqual(len(cube.sent[-1]["providers"]), 4)  # full rotation comes last
                if own == style:
                    self.assertNotIn("config", [m["type"] for m in cube.sent])

    def test_lost_command_or_reply_is_repeated(self):
        for lose in ("command", "reply"):
            with self.subTest(lose=lose):
                cube = FakePagesCube("mix", lose=lose)
                rc, files, _ = self._run(cube)
                self.assertEqual((rc, len(files), cube.style, cube.configs), (0, 4, "mix", 4))
                self.assertNotIn("overview", cube.shown)

    def test_style_is_restored_after_a_failure(self):
        for error in (RuntimeError("壞圖"), OSError("拔掉了"), KeyboardInterrupt()):
            with self.subTest(error=repr(error)):
                cube = FakePagesCube("mix")
                grab = mock.Mock(side_effect=[(1, 1, b"\0\0"), error])
                if isinstance(error, KeyboardInterrupt):
                    with self.assertRaises(KeyboardInterrupt):
                        self._run(cube, grab)
                else:
                    self.assertEqual(self._run(cube, grab)[0], 1)
                self.assertEqual(cube.style, "mix")

    def test_refused_switch_saves_nothing(self):
        rc, files, out = self._run(FakePagesCube("mix", obeys=False))
        self.assertEqual((rc, files), (1, []))
        self.assertIn("截圖失敗", out)

    def test_old_firmware_without_styles(self):
        cube = FakePagesCube("classic")
        self.assertEqual(self._run(cube, info={"config": {}})[0], 0)
        self.assertNotIn("config", [m["type"] for m in cube.sent])


class TestSpec17RotateMode(unittest.TestCase):
    def test_mode_is_sent_with_usage_and_changes_the_signature(self):
        demo = bridge.demo_providers()
        self.assertIs(bridge.build_frame(demo, 10, True)["smart"], True)
        self.assertIs(bridge.build_frame(demo, 10, False)["smart"], False)
        self.assertNotEqual(bridge.frame_signature(demo, 10, True), bridge.frame_signature(demo, 10, False))

    def test_option_is_saved_and_defaults_to_smart(self):
        run = TestSpec8V2StylesAndFourRows._run_main
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
                f.write('{"providers": ["claude"], "display": {"brightness": 30}}')
            rc, cfg, conn, loop = run(self, tmp, "--rotate-mode", "fixed")
            self.assertEqual((rc, cfg["rotate_mode"]), (0, "fixed"))
            self.assertEqual(cfg["display"], {"brightness": 30})  # not a cube setting: nothing written there
            conn.assert_not_called()
            loop.assert_not_called()
            self.assertEqual(run(self, tmp, "--rotate-mode", "smart")[1]["rotate_mode"], "smart")
            for text in ('{}', '{"rotate_mode": "fast"}'):
                with open(os.path.join(tmp, "config.json"), "w", encoding="utf-8") as f:
                    f.write(text)
                with mock.patch.object(bridge, "CONFIG_PATH", os.path.join(tmp, "config.json")):
                    self.assertEqual(bridge.load_config()["rotate_mode"], "smart")


class TestSpec18ParallelReads(unittest.TestCase):
    PIDS = ["claude", "codex", "antigravity", "copilot"]

    def _read(self, delay=0.0, broken=()):
        """Runs fetch_all against a fake CodexBar; returns (entries, log lines, seconds)."""
        lines = []

        def run(cmd, timeout=None, **kwargs):
            pid = cmd[cmd.index("--provider") + 1]
            # Finish in reverse order, so the result order cannot come from completion order.
            time.sleep(delay - 0.05 * self.PIDS.index(pid) if delay else 0)
            if broken and pid == broken[0]:
                raise bridge.subprocess.TimeoutExpired(cmd, timeout)
            if pid in broken:
                return mock.Mock(stdout=b"", stderr=b"boom", returncode=1)
            pct = 10 * (1 + self.PIDS.index(pid))
            out = bridge.json.dumps([{"provider": pid, "usage": {
                "primary": {"usedPercent": pct, "windowMinutes": 300}}}])
            return mock.Mock(stdout=out.encode(), stderr=b"", returncode=0)

        t0 = time.monotonic()
        with mock.patch.object(bridge.subprocess, "run", run), \
                mock.patch.object(bridge, "log", lines.append):
            entries = bridge.fetch_all("/mock", self.PIDS)
        return entries, lines, time.monotonic() - t0

    def test_all_providers_are_read_at_once_in_order(self):
        entries, lines, seconds = self._read(delay=1.0)
        self.assertLess(seconds, 2.0)  # one after another would take about 3.7 s
        self.assertEqual([e["name"] for e in entries], [bridge.PROVIDERS[p][0] for p in self.PIDS])
        self.assertEqual([e["rows"][0]["pct"] for e in entries], [10, 20, 30, 40])
        self.assertEqual([line.split()[0] for line in lines], self.PIDS)

    def test_timeout_or_failure_leaves_the_others_alone(self):
        entries, lines, _ = self._read(broken=("claude", "antigravity"))
        self.assertEqual([bool(e["error"]) for e in entries], [True, False, True, False])
        self.assertEqual([e["rows"][0]["pct"] for e in entries if not e["error"]], [20, 40])
        self.assertEqual(len(lines), 4)


class TestSpec12FindPort(unittest.TestCase):
    def run_find(self, esp, others=()):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(bridge, "espressif_usb_ports", return_value=list(esp)), \
             mock.patch.object(bridge, "candidate_ports", return_value=list(others)), \
             mock.patch.object(bridge, "load_config") as cfg, \
             mock.patch.object(sys, "argv", ["bridge", "--find-port"]), \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = bridge.main()
        cfg.assert_not_called()
        return rc, out.getvalue(), err.getvalue()

    def test_exactly_one_cube_prints_only_the_path(self):
        self.assertEqual(self.run_find(["/dev/cu.usbmodem1"], ["/dev/cu.usbmodem0", "/dev/cu.usbmodem1"]),
                         (0, "/dev/cu.usbmodem1\n", ""))

    def test_none_several_or_foreign_devices_fail_without_a_path(self):
        for esp, others, expected in (
            ([], [], "找不到方塊"),
            ([], ["/dev/cu.usbmodem9"], "/dev/cu.usbmodem9"),
            (["/dev/cu.usbmodem1", "/dev/cu.usbmodem2"], [], "找到 2 個 ESP32 裝置"),
        ):
            with self.subTest(esp=esp, others=others):
                rc, out, err = self.run_find(esp, others)
                self.assertNotEqual(rc, 0)
                self.assertEqual(out, "")  # nothing a $(...) could pass on to esptool
                self.assertIn(expected, err)

    def test_documents_do_not_take_the_first_port(self):
        root = os.path.dirname(HERE)
        for name in ("CLAUDE.md", "README.md", "燒錄說明.md", os.path.join("firmware", "flash.sh")):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                self.assertNotIn("ls /dev/cu.usbmodem* | head", f.read(), name)


if __name__ == "__main__":
    unittest.main()
