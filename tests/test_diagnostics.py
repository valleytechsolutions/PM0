"""Readiness reports must not connect hardware or disclose identifiers."""
from contextlib import redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pm0 import diagnostics
from pm0.backend import AccessStatus, Connection
from pm0.updater import BundleError


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.bundle = SimpleNamespace(path=Path("/private/user/bundle"),
            client=Path("/private/user/bundle/client/proxmark3"), sha="a" * 40, channel="master")
        self.patches = [patch.object(diagnostics, "find_client", return_value=self.bundle.client),
                        patch.object(diagnostics, "active_bundle", return_value=self.bundle),
                        patch.object(diagnostics, "discover_usb", return_value=[Connection("Private serial", "/dev/ttyACM0", "usb")]),
                        patch.object(diagnostics, "usb_access", return_value=AccessStatus(True, False, "private details")),
                        patch.object(diagnostics.shutil, "which", return_value="/usr/bin/bluetoothctl"),
                        patch.object(diagnostics.subprocess, "run", return_value=SimpleNamespace(
                            returncode=0, stdout="Controller AA:BB:CC:DD:EE:FF\n Name: private-host\n Powered: yes\n"))]
        self.mocks = [item.start() for item in self.patches]
        self.addCleanup(lambda: [item.stop() for item in reversed(self.patches)])

    def test_report_omits_identifiers_and_does_not_open_device(self):
        report = diagnostics.collect_diagnostics()
        serialized = json.dumps(report) + diagnostics.format_diagnostics(report)
        for secret in ("private", "AA:BB:CC:DD:EE:FF", "/dev/ttyACM0"):
            self.assertNotIn(secret, serialized)
        self.assertEqual(report["usb"], {"candidates": 1, "accessible": 0})
        self.mocks[-1].assert_called_once_with(["bluetoothctl", "show"], capture_output=True,
                                              text=True, timeout=4, check=False)
        self.assertFalse(report["bundle"]["files_verified"])

    def test_full_hash_check_is_explicit_and_catches_damage_without_path_leak(self):
        with patch.object(diagnostics, "load_manifest", side_effect=BundleError("bad /private/secret.bin")) as load:
            diagnostics.collect_diagnostics(check_radio=False)
            load.assert_not_called()
            report = diagnostics.collect_diagnostics(verify_bundle=True, check_radio=False)
        self.assertEqual(report["bundle"]["status"], "invalid")
        self.assertNotIn("secret.bin", json.dumps(report))
        self.mocks[-1].assert_not_called()

    def test_override_is_not_claimed_as_matching_bundle(self):
        self.mocks[0].return_value = Path("/elsewhere/client")
        self.assertFalse(diagnostics.collect_diagnostics()["client"]["matches_selected_bundle"])

    def test_manifest_channel_cannot_leak_arbitrary_private_metadata(self):
        for channel in ("private-host:/home/private-user", {"private": "secret"}):
            self.bundle.channel = channel
            report = diagnostics.collect_diagnostics(check_radio=False)
            self.assertEqual(report["bundle"]["channel"], "unknown")
            self.assertNotIn("private", json.dumps(report))

    def test_discovery_failure_is_sanitized(self):
        self.mocks[0].side_effect = OSError("private /home/person/client")
        report = diagnostics.collect_diagnostics(check_radio=False)
        self.assertFalse(report["client"]["available"])
        self.assertNotIn("/home/person", json.dumps(report) + diagnostics.format_diagnostics(report))

    def test_unavailable_or_powered_off_radio_does_not_change_controller(self):
        for output, code, expected in ((" Powered: no\n", 0, "off"), ("No controller", 1, "unavailable")):
            self.mocks[-1].return_value = SimpleNamespace(returncode=code, stdout=output)
            self.assertEqual(diagnostics.collect_diagnostics()["bluetooth"]["status"], expected)

    def test_private_report_never_overwrites_existing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            diagnostics.save_report(target, {"schema": 1})
            with self.assertRaises(FileExistsError):
                diagnostics.save_report(target, {"schema": 2})
            self.assertEqual(json.loads(target.read_text()), {"schema": 1})

    def test_cli_missing_client_returns_unready_without_sensitive_error_text(self):
        self.mocks[0].return_value = None
        self.mocks[1].return_value = None
        with redirect_stdout(io.StringIO()) as output:
            result = diagnostics.main(["--json", "--no-radio"])
        self.assertEqual(result, 1)
        self.assertFalse(json.loads(output.getvalue())["client"]["available"])

    def test_cli_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "report.json"
            target.write_text("keep")
            with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                self.assertEqual(diagnostics.main(["--output", str(target)]), 2)
            self.assertEqual(target.read_text(), "keep")
