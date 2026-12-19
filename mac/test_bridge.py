#!/usr/bin/env python3
# -*- coding: utf-8 -*-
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

        def fake_ioctl(fd, req, arg=0, mutate=False):
            if req == termios.TIOCMGET:
                arg[:] = struct.pack("I", termios.TIOCM_DTR)
                return 0
            if req == termios.TIOCMSET:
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


if __name__ == "__main__":
    unittest.main()
