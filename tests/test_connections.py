"""BlueZ setup behavior without requiring a radio."""

import unittest
from unittest.mock import patch
from types import SimpleNamespace

from pm0.connections import bluetooth_connection_choices, pair_blueshark, pair_bwm, scan_bluetooth
from pm0.backend import BluetoothDevice


class _FakeSession:
    def __init__(self, argv):
        self.argv = argv
        self.sent = []
        self.events = [
            [SimpleNamespace(kind="output", text="Enter PIN code:")],
            [SimpleNamespace(kind="output", text="Pairing successful")],
            [SimpleNamespace(kind="output", text="trust succeeded")],
        ]

    def start(self):
        pass

    def send_line(self, value):
        self.sent.append(value)

    def poll(self):
        return self.events.pop(0) if self.events else []

    def close(self):
        pass


class ConnectionTests(unittest.TestCase):
    def test_renamed_module_offers_explicit_classic_and_ble_choices(self):
        device = BluetoothDevice("01:23:45:67:89:ab", "My radio", "unknown", False)
        choices = bluetooth_connection_choices(device)
        self.assertEqual([(item.label, item.port, item.kind) for item in choices], [
            ("BT Classic: My radio", "bt:01:23:45:67:89:AB", "bt"),
            ("BLE: My radio", "ble:01:23:45:67:89:AB", "ble"),
        ])

    def test_known_module_offers_only_its_named_transport(self):
        device = BluetoothDevice("AA:BB:CC:DD:EE:FF", "BlueShark", "bt", False)
        self.assertEqual([item.port for item in bluetooth_connection_choices(device)],
                         ["bt:AA:BB:CC:DD:EE:FF"])

    def test_blueshark_pairing_uses_agent_prompt(self):
        session = _FakeSession(["bluetoothctl"])
        result = pair_blueshark("aa:bb:cc:dd:ee:ff", session_factory=lambda argv: session)
        self.assertTrue(result.paired)
        self.assertTrue(result.trusted)
        self.assertEqual(session.sent[:3], ["agent KeyboardOnly", "default-agent", "pair AA:BB:CC:DD:EE:FF"])
        self.assertIn("1234", session.sent)

    def test_bwm_pairing_uses_six_digit_passkey_and_releases_le_link(self):
        session = _FakeSession(["bluetoothctl"])
        session.events = [
            [SimpleNamespace(kind="output", text="\x1b[0;3")],
            [SimpleNamespace(kind="output", text=(
                "4m[CHG]\x1b[0m Device 01:23:45:67:89:AB RSSI: -55"))],
            *session.events,
        ]
        session.events[2][0].text = "Enter passkey:"
        known = [BluetoothDevice("01:23:45:67:89:AB", "BWM", "ble", False)]
        with patch("pm0.connections.discover_bluetooth", return_value=known):
            result = pair_bwm("01:23:45:67:89:ab", "482913", session_factory=lambda argv: session)
        self.assertTrue(result.paired)
        self.assertTrue(result.trusted)
        self.assertEqual(session.sent[:4], ["agent KeyboardOnly", "default-agent",
                                            "scan on", "pair 01:23:45:67:89:AB"])
        self.assertIn("482913", session.sent)
        self.assertLess(session.sent.index("trust 01:23:45:67:89:AB"),
                        session.sent.index("scan off"))
        self.assertLess(session.sent.index("scan off"),
                        session.sent.index("disconnect 01:23:45:67:89:AB"))

    def test_bwm_rejects_wrong_length_passkey_before_pairing(self):
        with self.assertRaisesRegex(ValueError, "exactly six digits"):
            pair_bwm("01:23:45:67:89:AB", "1234")

    def test_bwm_pairing_scans_when_saved_address_is_unknown_to_bluez(self):
        session = _FakeSession(["bluetoothctl"])
        session.events.insert(0, [SimpleNamespace(kind="output", text=(
            "[NEW] Device 01:23:45:67:89:AB CustomName"))])
        session.events[1][0].text = "Enter passkey:"
        with patch("pm0.connections.discover_bluetooth", return_value=[]):
            result = pair_bwm("01:23:45:67:89:AB", session_factory=lambda argv: session)
        self.assertTrue(result.paired)
        self.assertLess(session.sent.index("scan on"),
                        session.sent.index("pair 01:23:45:67:89:AB"))

    def test_bwm_does_not_pair_before_the_selected_module_has_a_scan_report(self):
        session = _FakeSession(["bluetoothctl"])
        session.events = [
            [SimpleNamespace(kind="output", text="[NEW] Device AA:BB:CC:DD:EE:FF OtherRadio")],
            [SimpleNamespace(kind="exit", text="", returncode=1)],
        ]
        with patch("pm0.connections.discover_bluetooth", return_value=[]), \
             self.assertRaisesRegex(RuntimeError, "exited during the BWM scan"):
            pair_bwm("01:23:45:67:89:AB", session_factory=lambda argv: session)
        self.assertNotIn("pair 01:23:45:67:89:AB", session.sent)
        self.assertIn("scan off", session.sent)

    def test_already_paired_bwm_does_not_require_a_new_scan_report(self):
        session = _FakeSession(["bluetoothctl"])
        session.events[0][0].text = "Already Paired"
        known = [BluetoothDevice("01:23:45:67:89:AB", "BWM", "ble", True)]
        with patch("pm0.connections.discover_bluetooth", return_value=known):
            result = pair_bwm("01:23:45:67:89:AB", session_factory=lambda argv: session)
        self.assertTrue(result.paired)
        self.assertNotIn("scan on", session.sent)

    def test_scan_stops_blue_radio_scan(self):
        commands = []

        def run(argv, **kwargs):
            commands.append(argv)
            return SimpleNamespace(returncode=0, stdout="Discovery started", stderr="")

        with patch("pm0.connections.discover_bluetooth", return_value=[]) as discover:
            self.assertEqual(scan_bluetooth(3, run=run), [])
        self.assertEqual(commands[-1], ["bluetoothctl", "scan", "off"])
        discover.assert_called_once()

    def test_failed_scan_does_not_present_stale_known_devices(self):
        commands = []

        def run(argv, **kwargs):
            commands.append(argv)
            return SimpleNamespace(returncode=1, stdout="No default controller available", stderr="")

        with patch("pm0.connections.discover_bluetooth") as discover, \
             self.assertRaisesRegex(RuntimeError, "adapter power"):
            scan_bluetooth(3, run=run)
        discover.assert_not_called()
        self.assertEqual(commands[-1], ["bluetoothctl", "scan", "off"])

    def test_controller_error_is_detected_even_when_bluetoothctl_exits_zero(self):
        def run(argv, **kwargs):
            return SimpleNamespace(returncode=0, stdout="No default controller available", stderr="")

        with self.assertRaisesRegex(RuntimeError, "adapter power"):
            scan_bluetooth(3, run=run)


if __name__ == "__main__":
    unittest.main()
