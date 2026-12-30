"""BlueZ setup behavior without requiring a radio."""

import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from pm0.connections import (automatic_bluetooth_candidates, bluetooth_connection_choices,
                             connect_bluetooth, connect_or_discover_bluetooth,
                             pair_blueshark, pair_bwm, scan_bluetooth)
from pm0.backend import BluetoothDevice, CommandResult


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
    def test_saved_module_reconnects_without_scanning_or_pairing(self):
        for scheme, model in (("bt", "PM3 RDV4"), ("ble", "PM5")):
            with self.subTest(scheme=scheme), \
                 patch("pm0.connections.scan_bluetooth") as scan, \
                 patch("pm0.connections.pair_blueshark") as classic_pair, \
                 patch("pm0.connections.pair_bwm") as ble_pair, \
                 patch("pm0.connections.run_command", return_value=CommandResult(
                     f"[=] device...... {model}", 0, False)) as run:
                endpoint = f"{scheme}:01:23:45:67:89:AB"
                link = connect_or_discover_bluetooth(Path("/client"), (endpoint, endpoint))
                self.assertEqual(link.connection.port, endpoint)
                self.assertEqual(run.call_args.kwargs["timeout"], 8)
                self.assertEqual(run.call_args.args[2], "hw version")
                scan.assert_not_called()
                classic_pair.assert_not_called()
                ble_pair.assert_not_called()

    def test_unreachable_saved_module_falls_back_to_fresh_discovery(self):
        fresh = BluetoothDevice("AA:BB:CC:DD:EE:FF", "PM5 BWM", "ble", False)
        with patch("pm0.connections.run_command", return_value=CommandResult("", 1, True)), \
             patch("pm0.connections.pair_blueshark") as pair, \
             patch("pm0.connections.scan_bluetooth", return_value=[fresh]) as scan:
            result = connect_or_discover_bluetooth(Path("/client"), ("bt:01:23:45:67:89:AB",))
        self.assertEqual(result, [fresh])
        pair.assert_not_called()
        scan.assert_called_once_with(25, fresh_only=True)

    def test_multiple_saved_modules_are_discovered_before_choosing(self):
        first = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", True)
        second = BluetoothDevice("AA:BB:CC:DD:EE:FF", "PM5 BWM", "ble", False)
        with patch("pm0.connections.connect_bluetooth") as connect, \
             patch("pm0.connections.scan_bluetooth", return_value=[first, second]):
            result = connect_or_discover_bluetooth(Path("/client"), (
                "bt:" + first.address, "ble:" + second.address))
        self.assertEqual(result, [first, second])
        connect.assert_not_called()

    def test_new_setup_does_not_probe_unverified_cached_radios(self):
        generic = BluetoothDevice("01:23:45:67:89:AB", "HC-05", "unknown", True)
        with patch("pm0.connections.connect_bluetooth") as connect, \
             patch("pm0.connections.scan_bluetooth", return_value=[generic]):
            self.assertEqual(connect_or_discover_bluetooth(Path("/client")), [])
        connect.assert_not_called()

    def test_cancel_during_reconnect_stops_before_discovery(self):
        stopped = False

        def cancelled_probe(*args, **kwargs):
            nonlocal stopped
            stopped = True
            raise RuntimeError("Bluetooth connection cancelled")

        with patch("pm0.connections.connect_bluetooth", side_effect=cancelled_probe), \
             patch("pm0.connections.scan_bluetooth") as scan, \
             self.assertRaisesRegex(RuntimeError, "cancelled"):
            connect_or_discover_bluetooth(Path("/client"), ("bt:01:23:45:67:89:AB",),
                                           cancelled=lambda: stopped)
        scan.assert_not_called()

    def test_cancelled_setup_never_starts_a_scan(self):
        with patch("pm0.connections.scan_bluetooth") as scan, \
             self.assertRaisesRegex(RuntimeError, "cancelled"):
            connect_or_discover_bluetooth(Path("/client"), cancelled=lambda: True)
        scan.assert_not_called()

    def test_failure_before_pin_prompt_explains_radio_reachability(self):
        session = _FakeSession(["bluetoothctl"])
        session.events = [[SimpleNamespace(kind="output", text=(
            "Failed to pair: org.bluez.Error.ConnectionAttemptFailed"))]]
        with self.assertRaisesRegex(RuntimeError, "no PIN/passkey request arrived"):
            pair_blueshark("01:23:45:67:89:AB", session_factory=lambda argv: session)
        self.assertNotIn("1234", session.sent)

    def test_automatic_discovery_recognizes_both_products_but_not_generic_radios(self):
        names = ["PM3_RDV4.0", "BlueShark", "Proxmark5", "PM5 BWM", "BWM-1234", "HC-05", "Keyboard"]
        devices = [BluetoothDevice(f"01:23:45:67:89:{i:02X}", name, "unknown", False)
                   for i, name in enumerate(names)]
        found = automatic_bluetooth_candidates(devices + devices[:1])
        self.assertEqual([item.transport_hint for item in found], ["bt", "bt", "ble", "ble", "ble"])

    def test_auto_scan_excludes_cached_devices_without_a_fresh_report(self):
        current = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", False)
        stale = BluetoothDevice("AA:BB:CC:DD:EE:FF", "Proxmark5", "ble", True)
        def run(argv, **kwargs):
            return SimpleNamespace(returncode=0, stdout="\x1b[0;34m[CHG]\x1b[0m Device 01:23:45:67:89:AB RSSI: -50", stderr="")
        with patch("pm0.connections.discover_bluetooth", return_value=[stale, current]):
            self.assertEqual(scan_bluetooth(3, run=run, fresh_only=True), [current])

    def test_verified_address_can_reconnect_when_name_is_missing(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "01-23-45-67-89-AB", "unknown", True)
        self.assertEqual(automatic_bluetooth_candidates([device]), [])
        found = automatic_bluetooth_candidates([device], ("bt:01:23:45:67:89:AB",))
        self.assertEqual(found[0].transport_hint, "bt")
        self.assertEqual(automatic_bluetooth_candidates([device], (
            "bt:01:23:45:67:89:AB", "ble:01:23:45:67:89:AB")), [])

    def test_blueshark_connect_pairs_once_then_checks_live_model(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "PM3_RDV4.0", "bt", False)
        with patch("pm0.connections.pair_blueshark") as pair, \
             patch("pm0.connections.run_command", return_value=CommandResult("[=] device...... PM3 RDV4", 0, False)) as run:
            pair.return_value.paired = True
            result = connect_bluetooth(Path("/client"), device)
        self.assertEqual(result.model, "rdv4")
        self.assertEqual(pair.call_args.args, (device.address, "1234"))
        self.assertEqual(pair.call_count, 1)
        self.assertEqual(run.call_args.args[1:], ("bt:" + device.address, "hw version"))

    def test_bwm_open_mode_checks_ble_without_creating_a_bond(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "Proxmark5", "ble", False)
        with patch("pm0.connections.pair_bwm") as pair, \
             patch("pm0.connections.run_command", return_value=CommandResult("[=] device...... PM5", 0, False)):
            result = connect_bluetooth(Path("/client"), device)
        pair.assert_not_called()
        self.assertEqual(result.connection.kind, "ble")

    def test_protected_bwm_pairs_only_when_code_supplied(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "Proxmark5", "ble", False)
        with patch("pm0.connections.pair_bwm") as pair, \
             patch("pm0.connections.run_command", return_value=CommandResult("[=] device...... PM5", 0, False)):
            pair.return_value.paired = True
            connect_bluetooth(Path("/client"), device, code="482913")
        self.assertEqual(pair.call_args.args, (device.address, "482913"))

    def test_wrong_model_or_timeout_never_returns_connected(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", True)
        for result in (CommandResult("device...... PM5", 0, False),
                       CommandResult("device...... PM3 RDV4", 0, True),
                       CommandResult("device...... PM3 RDV4", 1, False),
                       CommandResult("No hardware", 0, False)):
            with self.subTest(result=result), patch("pm0.connections.run_command", return_value=result), \
                 self.assertRaises(RuntimeError):
                connect_bluetooth(Path("/client"), device)

    def test_cancelled_connection_never_pairs_or_probes(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", False)
        with patch("pm0.connections.pair_blueshark") as pair, \
             patch("pm0.connections.run_command") as run, self.assertRaisesRegex(RuntimeError, "cancelled"):
            connect_bluetooth(Path("/client"), device, cancelled=lambda: True)
        pair.assert_not_called()
        run.assert_not_called()

    def test_pairing_cancellation_releases_agent_without_sending_pin(self):
        session = _FakeSession(["bluetoothctl"])
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            pair_blueshark("01:23:45:67:89:AB", session_factory=lambda argv: session, cancelled=lambda: True)
        self.assertNotIn("1234", session.sent)
        self.assertIn("cancel-pairing 01:23:45:67:89:AB", session.sent)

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
