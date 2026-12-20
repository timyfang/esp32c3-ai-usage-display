"""Unit tests for SD2 AI Usage Mac bridge (standard library only)."""

import os
import struct
import sys
import tempfile
import termios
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

    def test_all_six_styles_registered(self):
        self.assertEqual(set(bridge.UI_STYLES), {"classic", "dashboard", "dials", "big", "clock", "mix"})


if __name__ == "__main__":
    unittest.main()
