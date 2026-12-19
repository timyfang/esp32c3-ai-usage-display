#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for SD2 AI Usage Mac bridge (standard library only)."""

import os
import struct
import sys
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


if __name__ == "__main__":
    unittest.main()
