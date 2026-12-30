"""BlueZ discovery and pairing helpers for PM0 connection setup."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import time
from typing import Callable

from .backend import BluetoothDevice, Connection, discover_bluetooth, run_command, validate_endpoint


_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


@dataclass(frozen=True)
class PairingResult:
    address: str
    paired: bool
    trusted: bool
    detail: str


@dataclass(frozen=True)
class BluetoothLink:
    connection: Connection
    model: str
    version_output: str


def automatic_bluetooth_candidates(devices: list[BluetoothDevice],
                                   verified_endpoints: tuple[str, ...] = ()) -> list[BluetoothDevice]:
    """Recognize product names, never generic HC-05 radios, for automatic setup.

    A name is only a discovery hint. A successful live hardware reply is still
    required before the endpoint is saved or reported as connected.
    """
    known = {}
    for endpoint in verified_endpoints:
        endpoint = validate_endpoint(endpoint)
        scheme, address = endpoint.split(":", 1)
        if scheme in {"bt", "ble"}:
            known.setdefault(address, set()).add(scheme)
    found = {}
    for device in devices:
        address = validate_endpoint(f"bt:{device.address}")[3:]
        name = re.sub(r"[^a-z0-9]", "", device.name.lower())
        kind = ("ble" if name.startswith(("proxmark5", "pm5", "bwm")) else
                "bt" if name.startswith(("blueshark", "pm3rdv4", "proxmark3rdv4")) else None)
        previous = known.get(address, set())
        if kind is None and len(previous) == 1:
            kind = next(iter(previous))
        if kind:
            found[address] = BluetoothDevice(address, device.name, kind, device.paired)
    return list(found.values())


def connect_bluetooth(client: Path, device: BluetoothDevice, *, code: str | None = None,
                      progress: Callable[[str], None] = lambda message: None,
                      cancelled: Callable[[], bool] = lambda: False,
                      probe_timeout: int = 25, pair_if_needed: bool = True) -> BluetoothLink:
    """Pair Classic once if necessary, then verify the native RRG transport.

    BWM normally accepts an unbonded BLE connection. Bond it only when the user
    explicitly supplies a passkey. A quick reconnect can disable pairing and
    shorten the identity-check timeout. This helper never writes firmware.
    """
    from .flash import parse_version_output

    def stage(message):
        if cancelled():
            raise RuntimeError("Bluetooth connection cancelled")
        progress(message)

    if device.transport_hint not in {"bt", "ble"}:
        raise ValueError("Choose Bluetooth Classic or BLE for this renamed module")
    if not 1 <= probe_timeout <= 30:
        raise ValueError("Bluetooth identity timeout must be 1–30 seconds")
    if code is not None and not pair_if_needed:
        raise ValueError("A pairing code requires explicit pairing")
    connection = bluetooth_connection_choices(device)[0]
    if pair_if_needed and connection.kind == "bt" and (not device.paired or code is not None):
        stage("Pairing BlueShark…")
        paired = pair_blueshark(device.address, code or "1234", cancelled=cancelled)
        if not paired.paired:
            raise RuntimeError("BlueShark pairing was not confirmed")
    elif pair_if_needed and connection.kind == "ble" and code is not None:
        stage("Pairing Proxmark 5 BWM…")
        paired = pair_bwm(device.address, code, cancelled=cancelled)
        if not paired.paired:
            raise RuntimeError("BWM pairing was not confirmed")
    stage(f"Checking {connection.label} hardware over Bluetooth (up to {probe_timeout} seconds)…")
    result = run_command(client, connection.port, "hw version", timeout=probe_timeout)
    if result.timed_out or result.returncode != 0:
        raise RuntimeError("No live hardware reply. Check module power, range, and that another client is not using it.")
    evidence = parse_version_output(result.output, connection.port)
    expected = "rdv4" if connection.kind == "bt" else "pm5"
    if evidence.model != expected:
        raise RuntimeError("The hardware reply does not match this Bluetooth module. Select its endpoint manually.")
    stage("Hardware verified")
    label = "BlueShark · RDV4" if expected == "rdv4" else "Proxmark 5 · BWM"
    return BluetoothLink(Connection(label, connection.port, connection.kind),
                         evidence.model, result.output)


def connect_or_discover_bluetooth(
    client: Path, verified_endpoints: tuple[str, ...] = (), *,
    progress: Callable[[str], None] = lambda message: None,
    cancelled: Callable[[], bool] = lambda: False,
) -> BluetoothLink | list[BluetoothDevice]:
    """Try one previously verified module, then discover nearby candidates.

    Reconnection needs a new live identity response, but no advertisement or
    fresh pairing attempt. Multiple remembered modules go through discovery
    so the caller can choose among the products actually seen nearby.
    """
    def stage(message):
        if cancelled():
            raise RuntimeError("Bluetooth connection cancelled")
        progress(message)

    known = tuple(dict.fromkeys(validate_endpoint(item) for item in verified_endpoints))
    known = tuple(item for item in known if item.startswith(("bt:", "ble:")))
    if len(known) == 1:
        scheme, address = known[0].split(":", 1)
        label = "BlueShark" if scheme == "bt" else "PM5 BWM"
        stage(f"Reconnecting saved {label}…\nChecking live hardware (up to 8 seconds).")
        device = BluetoothDevice(address, label, scheme, False)
        try:
            return connect_bluetooth(client, device, progress=progress, cancelled=cancelled,
                                     probe_timeout=8, pair_if_needed=False)
        except (RuntimeError, OSError, ValueError):
            stage("Saved module did not reply. Searching nearby modules…")
    stage("Looking for BlueShark or PM5 BWM (up to 25 seconds)…\n"
          "Keep the module powered and close. Esc cancels.")
    devices = scan_bluetooth(25, fresh_only=True)
    stage("Checking discovered module names…")
    return automatic_bluetooth_candidates(devices, known)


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


def scan_bluetooth(seconds: int = 12, *, run: Callable = subprocess.run,
                   fresh_only: bool = False) -> list[BluetoothDevice]:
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
    devices = discover_bluetooth()
    if fresh_only:
        # BlueZ keeps old devices in its cache. Automatic setup may only use
        # addresses reported during this scan, not a device left at home.
        reports = _ANSI_ESCAPE.sub("", (result.stdout or "") + "\n" + (result.stderr or ""))
        seen = {address.upper() for address in re.findall(
            r"\[(?:NEW|CHG)\]\s+Device\s+((?:[0-9a-f]{2}:){5}[0-9a-f]{2})(?:\s|$)", reports, re.I)}
        devices = [device for device in devices if device.address.upper() in seen]
    return devices


def pair_blueshark(
    address: str,
    pin: str = "1234",
    *,
    timeout: float = 45,
    session_factory=None,
    cancelled: Callable[[], bool] = lambda: False,
) -> PairingResult:
    """Pair a BlueShark through BlueZ's interactive agent using a PTY.

    The PIN is sent to the agent prompt, not passed on the process command line
    or written to PM0 settings. A changed module PIN can be supplied by the UI.
    """
    if not pin.isdigit() or not 1 <= len(pin) <= 16:
        raise ValueError("Bluetooth PIN must be 1–16 digits")
    return _pair_bluetooth(address, pin, "bt", "BlueShark", timeout, session_factory,
                           cancelled=cancelled)


def pair_bwm(
    address: str,
    passkey: str = "123456",
    *,
    timeout: float = 45,
    session_factory=None,
    cancelled: Callable[[], bool] = lambda: False,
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
                           require_active_report=not already_paired, cancelled=cancelled)


def _pair_bluetooth(address: str, code: str, scheme: str, label: str,
                    timeout: float, session_factory,
                    *, require_active_report: bool = False,
                    cancelled: Callable[[], bool] = lambda: False) -> PairingResult:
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
        if cancelled():
            raise RuntimeError("Bluetooth connection cancelled")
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
                if cancelled():
                    raise RuntimeError("Bluetooth connection cancelled")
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
            if cancelled():
                raise RuntimeError("Bluetooth connection cancelled")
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
                    reason = re.search(r"org\.bluez\.error\.[a-z]+", lower)
                    detail = f" ({reason.group(0)})" if reason else ""
                    advice = ("check the passkey and module pairing mode" if sent_code else
                              "no PIN/passkey request arrived; check module power, range, and other connected clients")
                    raise RuntimeError(f"{label} pairing failed{detail}; {advice}")
            if paired:
                break
        if not paired:
            raise TimeoutError(f"{label} pairing did not complete; check power, range, and passkey")
        session.send_line(f"trust {mac}")
        trust_deadline = min(deadline, time.monotonic() + 5)
        while time.monotonic() < trust_deadline:
            if cancelled():
                raise RuntimeError("Bluetooth connection cancelled")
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
        if not paired:
            try:
                session.send_line(f"cancel-pairing {mac}")
            except (OSError, RuntimeError):
                pass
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
