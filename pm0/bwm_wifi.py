"""Private, one-shot BWM Wi-Fi setup through the pinned RRG client.

The upstream client accepts a Wi-Fi password only as a command argument. It
prints that command before running it, so this module keeps the child output
private and returns only a classified result. Callers must not pass the command
through PM0's persistent terminal, notebook, capture, or activity screens.
"""

from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import re
import signal
import subprocess
import threading

from .backend import validate_endpoint


_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_CONNECTED_IP = re.compile(r"\bWiFi\.{4,}\s+connected,\s*IP\s+(\d{1,3}(?:\.\d{1,3}){3})\b")
_HOSTNAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,30}[A-Za-z0-9])?\Z")
_OUTPUT_LIMIT = 64 * 1024


@dataclass(frozen=True)
class WifiJoinResult:
    joined: bool
    endpoint: str | None
    detail: str
    timed_out: bool = False


def _stop_client(proc: subprocess.Popen[bytes]) -> None:
    """Stop only the dedicated one-shot client, including its process group."""
    if proc.poll() is not None:
        return
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except ProcessLookupError:
            return
        except OSError:
            pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass


class WifiProcessGuard:
    """Cancel a private client even if it starts after the UI has closed."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def register(self, proc: subprocess.Popen[bytes]) -> bool:
        with self._lock:
            if self._process is not None:
                raise RuntimeError("A private Proxmark client is already registered")
            cancelled = self._cancelled
            if not cancelled:
                self._process = proc
        if cancelled:
            _stop_client(proc)
        return not cancelled

    def release(self, proc: subprocess.Popen[bytes]) -> None:
        with self._lock:
            if self._process is proc:
                self._process = None

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            proc = self._process
        if proc is not None:
            _stop_client(proc)


def _quoted_field(value: str, *, label: str, max_bytes: int) -> str:
    """Quote only values the current RRG parser can accept unambiguously."""
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > max_bytes:
        raise ValueError(f"{label} must be 1 to {max_bytes} UTF-8 bytes")
    # The client splits semicolons before parsing arguments. Backslash and
    # double-quote escaping have no documented round-trip guarantee here.
    if any(ord(ch) < 32 or ord(ch) == 127 or ch in ';"\\' for ch in value):
        raise ValueError(f"{label} contains a character unsupported by the current client")
    return f'"{value}"'


def _wifi_command(ssid: str, password: str | None, port: int,
                  hostname: str, udp: bool) -> str:
    ssid_arg = _quoted_field(ssid, label="SSID", max_bytes=32)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("Wi-Fi server port must be 1 to 65535")
    if not isinstance(hostname, str) or not _HOSTNAME.fullmatch(hostname):
        raise ValueError("Hostname must be a DNS label of at most 32 characters")
    if not isinstance(udp, bool):
        raise ValueError("UDP selection must be true or false")

    parts = ["pm5 bwm wifi on", "--ssid", ssid_arg]
    if password is not None:
        if not isinstance(password, str) or not 8 <= len(password) <= 63 or not password.isascii():
            raise ValueError("Wi-Fi password must be 8 to 63 ASCII characters")
        parts.extend(("--pwd", _quoted_field(password, label="Wi-Fi password", max_bytes=63)))
    parts.extend(("--port", str(port), "--hostname", hostname))
    if udp:
        parts.append("--udp")
    command = " ".join(parts)
    # The pinned client's piped-stdin command buffer is 256 bytes including
    # the line ending and NUL terminator.
    if len(command.encode("utf-8")) > 253:
        raise ValueError("Wi-Fi settings are too long for the current client")
    return command


def validate_bwm_wifi_settings(ssid: str, password: str | None, *,
                               port: int = 18888, hostname: str = "Proxmark5",
                               udp: bool = False) -> None:
    """Validate the guide fields without exposing the generated command."""
    _wifi_command(ssid, password, port, hostname, udp)


def _joined_address(private_output: bytearray) -> str | None:
    text = _ANSI_ESCAPE.sub("", private_output.decode("utf-8", errors="replace"))
    for line in text.splitlines():
        # The client echoes the complete command; never interpret that line as
        # a result, even if a password happens to resemble a status message.
        if "pm5 bwm wifi on" in line.lower():
            continue
        match = _CONNECTED_IP.search(line)
        if match is None:
            continue
        try:
            return str(ipaddress.IPv4Address(match.group(1)))
        except ipaddress.AddressValueError:
            continue
    return None


def run_bwm_wifi_join(client: Path | str, connection: str, *, ssid: str,
                      password: str | None, port: int = 18888,
                      hostname: str = "Proxmark5", udp: bool = False,
                      timeout: float = 90,
                      guard: WifiProcessGuard | None = None) -> WifiJoinResult:
    """Join BWM Wi-Fi without returning the echoed command or raw output.

    This starts a separate client with ``--incognito`` before any other option.
    The secret is sent over stdin, never in argv, an environment variable, or a
    PM0 result. The upstream client still holds it in process memory and sends
    it to the BWM; this is not protection from another privileged local process.
    The selected connection must be an existing PM5 USB or BLE link, confirmed
    by the calling UI. A guard lets app shutdown stop the child process. No
    physical success is implied by this helper alone.
    """
    if guard is not None and not isinstance(guard, WifiProcessGuard):
        raise TypeError("Wi-Fi process guard is invalid")
    if guard is not None and guard.cancelled:
        return WifiJoinResult(False, None, "BWM Wi-Fi session stopped; check Wi-Fi status")
    connection = validate_endpoint(connection)
    usb = connection.startswith("/dev/") and not connection.startswith("/dev/rfcomm")
    if not (usb or connection.startswith("ble:")):
        raise ValueError("Use an existing PM5 USB or BWM BLE link for Wi-Fi setup")
    if not isinstance(timeout, (int, float)) or not 0 < timeout <= 3600:
        raise ValueError("Timeout must be between 0 and 3600 seconds")
    command = _wifi_command(ssid, password, port, hostname, udp)
    client_path = Path(client)
    if not client_path.is_file() or not os.access(client_path, os.X_OK):
        raise FileNotFoundError("Proxmark client is missing or not executable")
    workdir = client_path.parent.parent if client_path.parent.name == "client" else client_path.parent
    argv = [str(client_path), "--incognito", "-p", connection, "-f"]
    try:
        proc = subprocess.Popen(
            argv, cwd=str(workdir), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=(os.name == "posix"),
        )
    except OSError:
        raise OSError("Could not start private Proxmark session") from None
    assert proc.stdin is not None and proc.stdout is not None

    private_output = bytearray()

    def drain() -> None:
        while True:
            try:
                chunk = proc.stdout.read(4096)
            except OSError:
                break
            if not chunk:
                break
            private_output.extend(chunk)
            if len(private_output) > _OUTPUT_LIMIT:
                del private_output[:len(private_output) - _OUTPUT_LIMIT]

    reader = threading.Thread(target=drain, name="pm0-private-client-output", daemon=True)
    reader_started = False
    input_failed = False
    try:
        if guard is not None and not guard.register(proc):
            proc.stdin.close()
            proc.wait()
            return WifiJoinResult(False, None, "BWM Wi-Fi session stopped; check Wi-Fi status")
        reader.start()
        reader_started = True
        try:
            proc.stdin.write((command + "\n").encode("utf-8"))
            proc.stdin.flush()
        except OSError:
            input_failed = True
        finally:
            try:
                proc.stdin.close()
            except OSError:
                input_failed = True
        try:
            proc.wait(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
            _stop_client(proc)
            proc.wait()
        reader.join(timeout=2)
        if guard is not None and guard.cancelled:
            return WifiJoinResult(False, None, "BWM Wi-Fi session stopped; check Wi-Fi status")
        address = _joined_address(private_output) if not timed_out and not input_failed else None
        if address is not None and proc.returncode == 0:
            scheme = "udp" if udp else "tcp"
            return WifiJoinResult(True, f"{scheme}:{address}:{port}", "BWM Wi-Fi connected")
        if timed_out:
            return WifiJoinResult(False, None, "Timed out waiting for BWM Wi-Fi; check Wi-Fi status before retrying", True)
        return WifiJoinResult(False, None, "BWM Wi-Fi setup did not confirm an IP address; check Wi-Fi status")
    finally:
        if proc.poll() is None:
            _stop_client(proc)
            proc.wait()
        if guard is not None:
            guard.release(proc)
        if reader_started and reader.is_alive():
            reader.join(timeout=2)
        private_output.clear()
        if not reader_started or not reader.is_alive():
            proc.stdout.close()
