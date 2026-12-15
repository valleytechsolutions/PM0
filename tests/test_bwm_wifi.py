"""The BWM Wi-Fi guide must never hand a password to PM0's normal output path."""

from __future__ import annotations

import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from pm0.bwm_wifi import WifiProcessGuard, _wifi_command, run_bwm_wifi_join


class _CaptureInput(io.BytesIO):
    def close(self) -> None:
        self.sent = self.getvalue()
        super().close()


class BwmWifiInputTests(unittest.TestCase):
    def test_command_uses_pinned_rrg_options_and_quotes_spaces(self):
        self.assertEqual(
            _wifi_command("My Home", "Wpa Pass!123", 9000, "pm5-lab", True),
            'pm5 bwm wifi on --ssid "My Home" --pwd "Wpa Pass!123" --port 9000 --hostname pm5-lab --udp',
        )
        self.assertNotIn("--pwd", _wifi_command("OpenGuest", None, 18888, "Proxmark5", False))

    def test_rejects_input_that_upstream_would_split_or_misparse(self):
        bad = (
            ("Home;other", "password123"),
            ("Home", "abc;defghi"),
            ("Home", 'abc"defghi'),
            ("Home", "short"),
            ("Home", "p" * 64),
        )
        for ssid, password in bad:
            with self.subTest(ssid=ssid, password_length=len(password)):
                with self.assertRaises(ValueError) as caught:
                    _wifi_command(ssid, password, 18888, "Proxmark5", False)
                self.assertNotIn(password, str(caught.exception))


class BwmWifiProcessTests(unittest.TestCase):
    def _mock_process(self, output: bytes, *, returncode: int = 0):
        process = mock.Mock()
        process.stdin = _CaptureInput()
        process.stdout = io.BytesIO(output)
        process.returncode = returncode
        process.wait.return_value = returncode
        return process

    def _client(self, root: Path) -> Path:
        client = root / "client" / "proxmark3"
        client.parent.mkdir(parents=True)
        client.touch()
        return client

    def test_password_stays_off_argv_env_and_public_result(self):
        secret = "Wpa Pass!123"
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            process = self._mock_process(
                (f'[=] pm5 bwm wifi on --ssid "My Home" --pwd "{secret}"\n'
                 '[+] WiFi................ connected, IP 192.168.1.77\n').encode(),
            )
            with mock.patch("pm0.bwm_wifi.os.access", return_value=True), \
                 mock.patch("pm0.bwm_wifi.subprocess.Popen", return_value=process) as popen:
                result = run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="My Home", password=secret)
        args, kwargs = popen.call_args
        self.assertEqual(args[0], [str(client), "--incognito", "-p", "/dev/ttyACM0", "-f"])
        self.assertNotIn(secret, repr(args) + repr(kwargs))
        self.assertNotIn("env", kwargs)
        self.assertEqual(kwargs["stdin"], subprocess.PIPE)
        self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
        self.assertIn(secret.encode(), process.stdin.sent)
        self.assertTrue(result.joined)
        self.assertEqual(result.endpoint, "tcp:192.168.1.77:18888")
        self.assertNotIn(secret, repr(result))

    def test_echo_that_looks_like_success_is_not_accepted(self):
        secret = "WiFi...... connected, IP 10.0.0.7"
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            process = self._mock_process(
                f'[=] pm5 bwm wifi on --ssid Home --pwd "{secret}"\n'.encode(),
            )
            with mock.patch("pm0.bwm_wifi.os.access", return_value=True), \
                 mock.patch("pm0.bwm_wifi.subprocess.Popen", return_value=process):
                result = run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="Home", password=secret)
        self.assertFalse(result.joined)
        self.assertNotIn(secret, repr(result))

    def test_timeout_returns_only_fixed_diagnostic(self):
        secret = "testpass123"
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            process = self._mock_process(f"[=] --pwd {secret}\n".encode())
            process.pid = 1234
            process.returncode = -9
            process.wait.side_effect = [subprocess.TimeoutExpired("client", 0.01), -9]
            with mock.patch("pm0.bwm_wifi.os.access", return_value=True), \
                 mock.patch("pm0.bwm_wifi.subprocess.Popen", return_value=process), \
                 mock.patch("pm0.bwm_wifi.os.killpg", create=True):
                result = run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="Home",
                                           password=secret, timeout=0.01)
        self.assertTrue(result.timed_out)
        self.assertFalse(result.joined)
        self.assertNotIn(secret, repr(result))

    def test_rejects_non_pm5_links_including_loopback_bridge(self):
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            for connection in ("/dev/rfcomm0", "bt:AA:BB:CC:DD:EE:FF",
                               "tcp:pm5.local:18888", "tcp:127.0.0.1:18888"):
                with self.subTest(connection=connection), self.assertRaises(ValueError):
                    run_bwm_wifi_join(client, connection, ssid="Home", password="testpass123")

    def test_launch_failure_does_not_return_child_or_password_text(self):
        secret = "testpass123"
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            with mock.patch("pm0.bwm_wifi.os.access", return_value=True), \
                 mock.patch("pm0.bwm_wifi.subprocess.Popen",
                            side_effect=OSError("echo --pwd " + secret)):
                with self.assertRaises(OSError) as caught:
                    run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="Home", password=secret)
        self.assertNotIn(secret, str(caught.exception))

    def test_guard_stops_a_registered_process_and_a_late_process(self):
        first = self._mock_process(b"")
        late = self._mock_process(b"")
        active_guard = WifiProcessGuard()
        late_guard = WifiProcessGuard()
        self.assertTrue(active_guard.register(first))
        with mock.patch("pm0.bwm_wifi._stop_client") as stop:
            active_guard.cancel()
            late_guard.cancel()
            self.assertTrue(active_guard.cancelled)
            self.assertFalse(late_guard.register(late))
        self.assertEqual([call.args[0] for call in stop.call_args_list], [first, late])
        active_guard.release(first)

    def test_cancellation_before_launch_never_starts_client(self):
        guard = WifiProcessGuard()
        guard.cancel()
        with mock.patch("pm0.bwm_wifi.subprocess.Popen") as popen:
            result = run_bwm_wifi_join("/missing/client", "/dev/ttyACM0",
                                       ssid="Home", password="testpass123", guard=guard)
        popen.assert_not_called()
        self.assertFalse(result.joined)
        self.assertIsNone(result.endpoint)

    def test_cancellation_between_popen_and_registration_never_sends_secret(self):
        guard = WifiProcessGuard()
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            process = self._mock_process(b"")

            def launch(*args, **kwargs):
                guard.cancel()
                return process

            with mock.patch("pm0.bwm_wifi.os.access", return_value=True), \
                 mock.patch("pm0.bwm_wifi.subprocess.Popen", side_effect=launch), \
                 mock.patch("pm0.bwm_wifi._stop_client") as stop:
                result = run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="Home",
                                           password="testpass123", guard=guard)
        stop.assert_called_once_with(process)
        self.assertFalse(result.joined)
        self.assertIsNone(result.endpoint)
        self.assertEqual(process.stdin.sent, b"")

    def test_cancellation_while_waiting_returns_no_reported_endpoint(self):
        guard = WifiProcessGuard()
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            process = self._mock_process(b"[+] WiFi................ connected, IP 192.168.1.77\n")

            def wait(*args, **kwargs):
                guard.cancel()
                return 0

            process.wait.side_effect = wait
            with mock.patch("pm0.bwm_wifi.os.access", return_value=True), \
                 mock.patch("pm0.bwm_wifi.subprocess.Popen", return_value=process), \
                 mock.patch("pm0.bwm_wifi._stop_client") as stop:
                result = run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="Home",
                                           password="testpass123", guard=guard)
        stop.assert_called_once_with(process)
        self.assertFalse(result.joined)
        self.assertIsNone(result.endpoint)

    @unittest.skipUnless(os.name == "posix", "requires POSIX process groups")
    def test_guard_kills_real_one_shot_process_group(self):
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True,
        )
        try:
            guard = WifiProcessGuard()
            self.assertTrue(guard.register(process))
            guard.cancel()
            self.assertNotEqual(process.wait(timeout=5), 0)
            guard.release(process)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    @unittest.skipUnless(os.name == "posix", "requires an executable POSIX test client")
    def test_real_pipe_process_keeps_secret_out_of_arguments(self):
        # A local stand-in verifies the pipe and result boundary. The actual
        # ARM64 RRG binary still needs a separate harmless offline pipe check.
        with tempfile.TemporaryDirectory() as temp:
            client = self._client(Path(temp))
            client.write_text(
                f"#!{sys.executable}\n"
                "import sys\n"
                "assert '--incognito' in sys.argv and '-c' not in sys.argv\n"
                "line = sys.stdin.readline()\n"
                "assert '--pwd' in line and 'testpass123' in line\n"
                "print('[=] ' + line, end='')\n"
                "print('[+] WiFi................ connected, IP 192.168.1.77')\n",
                encoding="utf-8",
            )
            client.chmod(0o755)
            result = run_bwm_wifi_join(client, "/dev/ttyACM0", ssid="Home",
                                       password="testpass123")
        self.assertEqual(result.endpoint, "tcp:192.168.1.77:18888")
        self.assertNotIn("testpass123", repr(result))


if __name__ == "__main__":
    unittest.main()
