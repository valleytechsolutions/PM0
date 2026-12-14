"""BlueZ discovery and pairing helpers for PM0 connection setup."""

from __future__ import annotations

from dataclasses import dataclass
import re
import subprocess
import time
from typing import Callable

from .backend import BluetoothDevice, Connection, discover_bluetooth, validate_endpoint


_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


@dataclass(frozen=True)
class PairingResult:
    address: str
    paired: bool
    trusted: bool
    detail: str


def bluetooth_connection_choices(device: BluetoothDevice) -> list[Connection]:
    """Offer both wire protocols when a device name gives no transport hint.

    A renamed module is still discoverable by address, but its advertised name
    cannot establish whether the upstream client needs ``bt:`` or ``ble:``.
    These are only UI choices; pairing and connection require a later action.
    """
    address = validate_endpoint(f"ble:{device.address}")[4:]
    if device.transport_hint == "bt":
        return [Connection(device.name, f"bt:{address}", "bt")]
    if device.transport_hint == "ble":
        return [Connection(device.name, f"ble:{address}", "ble")]
    return [
        Connection(f"BT Classic: {device.name}", f"bt:{address}", "bt"),
        Connection(f"BLE: {device.name}", f"ble:{address}", "ble"),
    ]


def scan_bluetooth(seconds: int = 12, *, run: Callable = subprocess.run) -> list[BluetoothDevice]:
    """Perform a bounded BlueZ scan, including devices with unknown transport."""
    if not 3 <= seconds <= 60:
        raise ValueError("Scan duration must be 3–60 seconds")
    try:
        result = run(["bluetoothctl", "--timeout", str(seconds), "scan", "on"],
                     capture_output=True, text=True, timeout=seconds + 5, check=False)
    except FileNotFoundError as exc:
        raise RuntimeError("Bluetooth scan needs bluetoothctl from BlueZ") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Bluetooth scan timed out; check the radio and Bluetooth service") from exc
    finally:
        try:
            run(["bluetoothctl", "scan", "off"], capture_output=True, text=True, timeout=5, check=False)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
    output = ((result.stdout or "") + "\n" + (result.stderr or "")).lower()
    if result.returncode or "no default controller available" in output or "failed to start discovery" in output:
        raise RuntimeError("Bluetooth scan could not start; check adapter power and Bluetooth service")
    return discover_bluetooth()


def pair_blueshark(
    address: str,
    pin: str = "1234",
    *,
    timeout: float = 45,
    session_factory=None,
) -> PairingResult:
    """Pair a BlueShark through BlueZ's interactive agent using a PTY.

    The PIN is sent to the agent prompt, not passed on the process command line
    or written to PM0 settings. A changed module PIN can be supplied by the UI.
    """
    if not pin.isdigit() or not 1 <= len(pin) <= 16:
        raise ValueError("Bluetooth PIN must be 1–16 digits")
    return _pair_bluetooth(address, pin, "bt", "BlueShark", timeout, session_factory)


def pair_bwm(
    address: str,
    passkey: str = "123456",
    *,
    timeout: float = 45,
    session_factory=None,
) -> PairingResult:
    """Bond a pairing-protected PM5 BWM over BLE with its six-digit passkey.

    BWM pairing is optional and off by default. This action is only needed when
    the module has `pm5 bwm ble pairing --on` enabled. The passkey is sent to a
    BlueZ agent prompt and is never saved in PM0 settings.
    """
    if not passkey.isdigit() or len(passkey) != 6:
        raise ValueError("BWM BLE passkey must be exactly six digits")
    mac = validate_endpoint("ble:" + address)[4:]
    # A cached BlueZ device object does not prove an unbonded BWM is currently
    # advertising. Keep discovery active in the pairing session until a fresh
    # report for this address appears; LE pairing needs that active report.
    known = discover_bluetooth()
    already_paired = any(device.address == mac and device.paired for device in known)
    return _pair_bluetooth(mac, passkey, "ble", "BWM", timeout, session_factory,
                           require_active_report=not already_paired)


def _pair_bluetooth(address: str, code: str, scheme: str, label: str,
                    timeout: float, session_factory,
                    *, require_active_report: bool = False) -> PairingResult:
    endpoint = validate_endpoint(f"{scheme}:{address}")
    mac = endpoint[len(scheme) + 1:]
    if not 1 <= timeout <= 120:
        raise ValueError("Pairing timeout must be 1–120 seconds")
    if session_factory is None:
        from .terminal import ProcessSession
        session_factory = ProcessSession
    session = session_factory(["bluetoothctl"])
    paired = trusted = sent_code = scanning = False
    recent = ""
    deadline = time.monotonic() + timeout
    try:
        session.start()
        session.send_line("agent KeyboardOnly")
        session.send_line("default-agent")
        if require_active_report:
            session.send_line("scan on")
            scanning = True
            report = re.compile(r"\[(?:NEW|CHG)\]\s+Device\s+" + re.escape(mac) + r"(?:\s|$)", re.I)
            scan_output = ""
            found = False
            while time.monotonic() < deadline:
                events = session.poll()
                for event in events:
                    if event.kind == "exit":
                        raise RuntimeError("Bluetooth pairing agent exited during the BWM scan")
                    scan_output = (scan_output + (event.text or ""))[-1024:]
                    clean_scan = _ANSI_ESCAPE.sub("", scan_output)
                    lower_scan = clean_scan.lower()
                    if ("no default controller available" in lower_scan or
                            "failed to start discovery" in lower_scan):
                        raise RuntimeError("BWM scan could not start; check adapter power and Bluetooth service")
                    if report.search(clean_scan):
                        found = True
                if found:
                    break
                time.sleep(0.05)
            if not found:
                raise TimeoutError("BWM not found in an active Bluetooth scan; check power and radio, then retry")
        session.send_line(f"pair {mac}")
        while time.monotonic() < deadline:
            events = session.poll()
            if not events:
                time.sleep(0.05)
                continue
            for event in events:
                if event.kind == "exit":
                    raise RuntimeError("Bluetooth pairing agent exited before pairing completed")
                value = event.text or ""
                recent = (recent + value.lower())[-256:]
                lower = _ANSI_ESCAPE.sub("", recent)
                if ("enter pin" in lower or "pin code" in lower or "enter passkey" in lower) and not sent_code:
                    session.send_line(code)
                    sent_code = True
                if "pairing successful" in lower or "already paired" in lower:
                    paired = True
                if "failed to pair" in lower or "authenticationfailed" in lower:
                    raise RuntimeError(f"{label} pairing failed; check the passkey and module pairing mode")
            if paired:
                break
        if not paired:
            raise TimeoutError(f"{label} pairing did not complete; check power, range, and passkey")
        session.send_line(f"trust {mac}")
        trust_deadline = min(deadline, time.monotonic() + 5)
        while time.monotonic() < trust_deadline:
            events = session.poll()
            for event in events:
                value = event.text or ""
                if "trust succeeded" in value.lower() or "already trusted" in value.lower():
                    trusted = True
            if trusted:
                break
            time.sleep(0.05)
        detail = "Paired and trusted" if trusted else "Paired; trust status not confirmed"
        return PairingResult(mac, True, trusted, detail)
    finally:
        if scanning:
            try:
                session.send_line("scan off")
            except (OSError, RuntimeError):
                pass
        if scheme == "ble":
            # Keep the bond, but release BlueZ's active LE connection before the
            # upstream client opens its own raw L2CAP/ATT socket.
            try:
                session.send_line(f"disconnect {mac}")
            except (OSError, RuntimeError):
                pass
        try:
            session.send_line("quit")
        except (OSError, RuntimeError):
            pass
        session.close()
