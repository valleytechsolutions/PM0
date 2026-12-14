"""Host-side checks for PM0's device and process boundary."""

from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from pm0.backend import (
    CommandResult,
    MAX_OUTPUT_BYTES,
    _parse_bluetooth_devices,
    discover_usb,
    find_client,
    probe_usb_identity,
    run_command,
    usb_access,
    validate_endpoint,
)


class EndpointTests(unittest.TestCase):
    def test_supported_usb_and_wireless_forms(self):
        self.assertEqual(validate_endpoint("/dev/ttyACM0"), "/dev/ttyACM0")
        self.assertEqual(validate_endpoint("/dev/serial/by-id/usb-Proxmark3-if00"),
                         "/dev/serial/by-id/usb-Proxmark3-if00")
        self.assertEqual(validate_endpoint("/dev/rfcomm0"), "/dev/rfcomm0")
        self.assertEqual(validate_endpoint("bt:aa:bb:cc:dd:ee:ff"), "bt:AA:BB:CC:DD:EE:FF")
        self.assertEqual(validate_endpoint("ble:01:23:45:67:89:AB"), "ble:01:23:45:67:89:AB")
        self.assertEqual(validate_endpoint("tcp:pm5.local"), "tcp:pm5.local:18888")
        self.assertEqual(validate_endpoint("tcp:192.168.1.2:18888"), "tcp:192.168.1.2:18888")
        self.assertEqual(validate_endpoint("udp:pm5.local"), "udp:pm5.local:18888")

    def test_invalid_endpoint_never_reaches_client(self):
        invalid = ("", " /dev/ttyACM0", "-p", "/dev/../etc/passwd",
                   "bt:AA:BB:CC", "ble:anything", "tcp:host:0",
                   "tcp:host:65536", "tcp:bad host:18888", "tcp:host:18888\nother")
        for endpoint in invalid:
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                validate_endpoint(endpoint)


class DiscoveryTests(unittest.TestCase):
    def test_lists_serial_candidates_and_prefers_stable_link(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            acm = root / "ttyACM0"
            usb = root / "ttyUSB1"
            ignored = root / "ttyS0"
            for path in (acm, usb, ignored):
                path.touch()
            by_id = root / "serial" / "by-id"
            by_id.mkdir(parents=True)
            try:
                (by_id / "usb-Proxmark3-if00").symlink_to(acm)
            except OSError as exc:
                self.skipTest(f"Host disallows symlinks: {exc}")
            connections = discover_usb(root)
            self.assertEqual([c.port for c in connections],
                             [str(by_id / "usb-Proxmark3-if00"), str(usb)])
            self.assertTrue(all(c.kind == "usb" for c in connections))

    def test_missing_dev_root_returns_empty_list(self):
        self.assertEqual(discover_usb(Path("/path/that/does/not/exist")), [])

    def test_usb_identity_never_uses_shared_id_as_model_proof(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            node = root / "class" / "tty" / "ttyACM0" / "device"
            node.mkdir(parents=True)
            for name, value in (("idVendor", "9ac4"), ("idProduct", "4b8f"), ("product", "Proxmark3")):
                (node / name).write_text(value, encoding="utf-8")
            identity = probe_usb_identity("/dev/ttyACM0", root)
            self.assertEqual(identity.model_hint, "PM3")
            self.assertEqual(identity.confidence, "ambiguous")
            (node / "product").write_text("Proxmark5", encoding="utf-8")
            identity = probe_usb_identity("/dev/ttyACM0", root)
            self.assertEqual(identity.model_hint, "PM5")
            self.assertEqual(identity.confidence, "identified")

    def test_bluetooth_discovery_parses_module_names_and_pairing(self):
        devices = _parse_bluetooth_devices(
            "Device AA:BB:CC:DD:EE:FF BlueShark\nDevice 01:02:03:04:05:06 Proxmark5 BWM\n",
            "Device AA:BB:CC:DD:EE:FF BlueShark\n",
        )
        self.assertEqual([(d.transport_hint, d.paired) for d in devices], [("bt", True), ("ble", False)])

    def test_usb_access_reports_missing_port(self):
        result = usb_access("/definitely/missing/ttyACM0")
        self.assertFalse(result.readable)
        self.assertIn("disconnected", result.detail)


class ClientTests(unittest.TestCase):
    def test_explicit_client_override_does_not_fall_back(self):
        with mock.patch.dict(os.environ, {"PM0_PM3_BIN": "/missing/pm3"}):
            self.assertIsNone(find_client())

    def test_versioned_client_is_preferred(self):
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "pm0" / "client" / "current" / "client" / "proxmark3"
            binary.parent.mkdir(parents=True)
            binary.touch()
            binary.chmod(0o755)
            with mock.patch.dict(os.environ, {"XDG_DATA_HOME": temp}, clear=False), \
                 mock.patch("pm0.backend.shutil.which", return_value=None):
                self.assertEqual(find_client(), binary)

    def test_client_call_uses_argv_without_shell_and_captures_output(self):
        process = mock.Mock()
        process.stdout = io.BytesIO(b"\x1b[32mPM3\x1b[0m\r\nversion 1\n")
        process.returncode = 0
        process.wait.return_value = 0
        with mock.patch("pm0.backend._executable", return_value=True), \
             mock.patch("pm0.backend.subprocess.Popen", return_value=process) as popen:
            result = run_command(Path("/opt/pm-zero/proxmark3/pm3"), "/dev/ttyACM0", "hw version")
        self.assertEqual(result, CommandResult("PM3\nversion 1", 0, False))
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(Path("/opt/pm-zero/proxmark3/pm3")), "-p", "/dev/ttyACM0", "-f", "--incognito", "-c", "hw version"])
        self.assertEqual(kwargs["cwd"], str(Path("/opt/pm-zero/proxmark3")))
        self.assertNotIn("shell", kwargs)

    def test_direct_client_runs_from_its_repo_root(self):
        process = mock.Mock()
        process.stdout = io.BytesIO(b"ok\n")
        process.returncode = 0
        process.wait.return_value = 0
        binary = Path("/tmp/proxmark3/client/proxmark3")
        with mock.patch("pm0.backend._executable", return_value=True), \
             mock.patch("pm0.backend.subprocess.Popen", return_value=process) as popen:
            run_command(binary, "/dev/ttyACM0", "hw version")
        self.assertEqual(popen.call_args.kwargs["cwd"], str(binary.parent.parent))

    def test_large_output_is_bounded_and_retains_latest_lines(self):
        process = mock.Mock()
        process.stdout = io.BytesIO(b"early\n" + b"x" * (MAX_OUTPUT_BYTES + 1024) + b"\nlast line\n")
        process.returncode = 0
        process.wait.return_value = 0
        with mock.patch("pm0.backend._executable", return_value=True), \
             mock.patch("pm0.backend.subprocess.Popen", return_value=process):
            result = run_command(Path("/tmp/proxmark3/client/proxmark3"), "/dev/ttyACM0", "hw version")
        self.assertTrue(result.output.startswith("[Earlier output omitted]"))
        self.assertTrue(result.output.endswith("last line"))
        self.assertNotIn("early", result.output)

    def test_timeout_stops_process(self):
        process = mock.Mock()
        process.stdout = io.BytesIO(b"waiting\n")
        process.returncode = -9
        process.wait.side_effect = [subprocess.TimeoutExpired("pm3", 0.1), 0]
        with mock.patch("pm0.backend._executable", return_value=True), \
             mock.patch("pm0.backend.subprocess.Popen", return_value=process), \
             mock.patch("pm0.backend.os.killpg", create=True) as killpg:
            result = run_command(Path("/opt/pm-zero/proxmark3/pm3"), "tcp:pm5.local:18888", "hf search", timeout=0.1)
        self.assertTrue(result.timed_out)
        if os.name == "posix":
            killpg.assert_called_once()
        else:
            process.kill.assert_called_once()

    def test_rejects_multiline_command(self):
        with self.assertRaises(ValueError):
            run_command("/missing/pm3", "/dev/ttyACM0", "hw version\nhf search")


if __name__ == "__main__":
    unittest.main()
