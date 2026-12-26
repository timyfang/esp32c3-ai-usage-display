"""Exercise the bridge loop with a simulated clock, serial link and IPC wakeups."""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_usage_bridge as bridge


class EndLoop(Exception):
    pass


class TestBridgeLoop(unittest.TestCase):
    def run_bridge(self, until, locked, fetch, hello_at=None, alert_at=None, mtime=lambda: 0):
        now = 0
        sent = []
        first_result = threading.Event()
        cube = mock.Mock(path="/mock")
        cube.send.side_effect = lambda m: sent.append((now, m))
        hello = {"type": "hello", "board": bridge.BOARD_ID, "fw": "2.0.0"}

        def receive(*args):
            nonlocal hello_at
            if hello_at is not None and now >= hello_at:
                hello_at = None
                return [hello]
            return []

        def drain(sock):
            nonlocal alert_at
            if alert_at is not None and now >= alert_at:
                alert_at = None
                return [{"type": "alert", "kind": "perm", "title": "test", "ttl": 60}]
            return []

        def poll(*args, **kwargs):
            result = fetch(*args, **kwargs)
            first_result.set()
            return result

        def advance(delay):
            nonlocal now
            if not now:
                self.assertTrue(first_result.wait(2), "initial poll never ran")
            if now >= until:
                raise EndLoop
            now = round(now + delay, 6)
            if alert_at is not None:
                now = min(now, alert_at)

        def wait(*args):
            advance(args[-1])
            return (args[0] if now == alert_at else []), [], []

        cube.read_messages.side_effect = receive
        cfg = dict(bridge.DEFAULT_CONFIG, display={"style": "dials"}, poll_seconds=180,
                   providers=["claude", "codex", "antigravity", "copilot"])
        clock = mock.Mock(time=lambda: 1800000000 + now, monotonic=lambda: 10000 + now, sleep=advance)
        with mock.patch.multiple(
            bridge, time=clock, select=mock.Mock(select=wait), config_mtime=mtime,
            connect=lambda *a, **kw: (cube, hello), is_mac_locked_or_asleep=lambda: locked(now),
            find_codexbar=lambda: "/mock", fetch_all=poll, log=mock.Mock(),
            IPC_SOCKET_PATH="", open_ipc_socket=mock.Mock(), drain_ipc_messages=drain,
            rotate_log_if_needed=mock.Mock(),
        ), self.assertRaises(EndLoop):
            bridge.cmd_run(cfg, False)
        return sent

    def test_slow_poll_keeps_lock_alert_and_heartbeat_responsive(self):
        started, release = threading.Event(), threading.Event()
        data = bridge.demo_providers()
        first = True
        main = threading.current_thread()

        def fetch(*args, **kwargs):
            nonlocal first
            if first:
                first = False
                return data
            self.assertIsNot(threading.current_thread(), main, "CodexBar blocked the bridge loop")
            started.set()
            release.wait(3)
            return data

        def locked(t):
            if t >= 181:
                self.assertTrue(started.wait(2), "second poll did not start")
            if t >= 244:
                release.set()
            return t >= 181

        try:
            frames = self.run_bridge(246, locked, fetch, alert_at=181)
        finally:
            release.set()
        self.assertTrue(any(t < 180 and m["type"] == "usage" for t, m in frames))
        self.assertTrue(any(181 <= t <= 184 and m == {"type": "screen", "off": True}
                            for t, m in frames))
        self.assertTrue(any(181 <= t < 181.2 and m["type"] == "alert" for t, m in frames))
        self.assertTrue(any(181 < t <= 212 and m["type"] == "ping" for t, m in frames))

    def test_reboot_on_open_port_resends_screen_config_and_usage(self):
        data = bridge.demo_providers()
        frames = self.run_bridge(40, lambda t: 20 <= t < 32, lambda *a, **kw: data, hello_at=25)
        self.assertTrue(any(t < 20 and m["type"] == "usage" for t, m in frames))
        self.assertTrue(any(25 <= t <= 28 and m == {"type": "screen", "off": True}
                            for t, m in frames))
        self.assertTrue(any(t >= 25 and m.get("style") == "dials" for t, m in frames))
        self.assertTrue(any(t >= 25 and m.get("providers") == data for t, m in frames))

    def test_rotate_mode_change_is_sent_at_once(self):
        """SPEC-17: switching the mode while the program runs resends the usage frame."""
        data = bridge.demo_providers()
        modes = iter(["fixed"])
        cfg = dict(bridge.DEFAULT_CONFIG, providers=["claude", "codex", "antigravity", "copilot"])
        changed = {"at": None}

        def locked(t):
            if t >= 20 and changed["at"] is None:
                changed["at"] = t
            return False

        with mock.patch.object(bridge, "load_config", lambda: dict(cfg, rotate_mode=next(modes))):
            frames = self.run_bridge(40, locked, lambda *a, **kw: data,
                                     mtime=lambda: 1 if changed["at"] is not None else 0)
        usage = [(t, m["smart"]) for t, m in frames if m["type"] == "usage"]
        self.assertEqual([smart for _, smart in usage], [True, False])
        self.assertLessEqual(usage[1][0] - changed["at"], 3)


if __name__ == "__main__":
    unittest.main()
