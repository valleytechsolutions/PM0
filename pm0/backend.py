"""Device discovery and invocation of the upstream Proxmark3 client.

PM0 delegates the wire protocol to RfidResearchGroup's client.  This
module never constructs a shell command or opens a serial device itself.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import threading


MAX_OUTPUT_BYTES = 64 * 1024
_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\Z")
_HOST_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z")


@dataclass(frozen=True)
class Connection:
    label: str
    port: str
    kind: str


@dataclass(frozen=True)
class DeviceIdentity:
    """USB identity hint; firmware flashing must also check the live device."""

    model_hint: str
    vendor_id: str | None
    product_id: str | None
    product: str | None
    serial: str | None
    confidence: str


@dataclass(frozen=True)
class BluetoothDevice:
    address: str
    name: str
    transport_hint: str
    paired: bool


@dataclass(frozen=True)
class AccessStatus:
    readable: bool
    writable: bool
    detail: str


@dataclass(frozen=True)
class CommandResult:
    output: str
    returncode: int | None
    timed_out: bool


def discover_usb(dev_root: Path = Path("/dev")) -> list[Connection]:
    """List Linux USB serial candidates, preferring stable /dev/serial/by-id names.

    Detection is deliberately broad: Proxmark clones can have different USB
    descriptors.  A listed port is a candidate, not proof that it is a PM3.
    """
    dev_root = Path(dev_root)
    found: list[Connection] = []
    seen: set[Path] = set()
    by_id = dev_root / "serial" / "by-id"
    if by_id.is_dir():
        for link in sorted(by_id.iterdir()):
            try:
                target = link.resolve(strict=True)
            except OSError:
                continue
            if not _usb_serial_name(target.name) or target in seen:
                continue
            seen.add(target)
            label = link.name.replace("usb-", "").replace("_", " ")
            found.append(Connection(label=label, port=str(link), kind="usb"))

    for pattern in ("ttyACM*", "ttyUSB*"):
        for path in sorted(dev_root.glob(pattern)):
            try:
                target = path.resolve(strict=True)
            except OSError:
                continue
            if target in seen:
                continue
            seen.add(target)
            found.append(Connection(label=f"USB serial {path.name}", port=str(path), kind="usb"))
    return found


def _usb_serial_name(name: str) -> bool:
    return bool(re.fullmatch(r"tty(?:ACM|USB)\d+", name))


def _read_attribute(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip() or None
    except OSError:
        return None


def probe_usb_identity(port: str | Path, sysfs_root: Path = Path("/sys")) -> DeviceIdentity:
    """Read USB product strings from sysfs without opening the serial port.

    A PM5 and a modern PM3 can share a USB VID:PID, so IDs alone must never
    select firmware. A missing product string is deliberately ambiguous.
    """
    tty = Path(port).resolve().name
    if not _usb_serial_name(tty):
        return DeviceIdentity("unknown", None, None, None, None, "unknown")
    node = (Path(sysfs_root) / "class" / "tty" / tty / "device").resolve()
    vendor = product_id = product = serial = None
    for parent in (node, *list(node.parents)[:8]):
        if not vendor:
            vendor = _read_attribute(parent / "idVendor")
        if not product_id:
            product_id = _read_attribute(parent / "idProduct")
        if not product:
            product = _read_attribute(parent / "product")
        if not serial:
            serial = _read_attribute(parent / "serial")
        if vendor and product_id and product:
            break
    name = (product or "").lower().replace(" ", "")
    if "proxmark5" in name or "pm5" in name:
        model, confidence = "PM5", "identified"
    elif "rdv4" in name:
        model, confidence = "PM3RDV4", "identified"
    elif "proxmark3" in name or "pm3" in name:
        model, confidence = "PM3", "ambiguous"
    else:
        model, confidence = "unknown", "unknown"
    return DeviceIdentity(model, vendor, product_id, product, serial, confidence)


def usb_access(port: str | Path) -> AccessStatus:
    """Report whether the current app user can read and write a USB port."""
    path = Path(port)
    readable, writable = os.access(path, os.R_OK), os.access(path, os.W_OK)
    if not path.exists():
        detail = "Device is disconnected"
    elif not readable or not writable:
        detail = "Serial access denied; check dialout membership and replug after loading the udev rule"
    else:
        detail = "Serial access ready"
    return AccessStatus(readable, writable, detail)


_BT_LINE = re.compile(r"(?:^|\s)Device\s+((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\s+(.+)$")


def _parse_bluetooth_devices(all_text: str, paired_text: str) -> list[BluetoothDevice]:
    paired = {m.group(1).upper() for line in paired_text.splitlines() if (m := _BT_LINE.search(line))}
    devices: list[BluetoothDevice] = []
    seen: set[str] = set()
    for line in all_text.splitlines():
        match = _BT_LINE.search(line)
        if not match:
            continue
        address, name = match.group(1).upper(), match.group(2).strip()
        if address in seen:
            continue
        seen.add(address)
        lower = name.lower()
        kind = "ble" if "proxmark5" in lower or "pm5" in lower or "bwm" in lower else (
            "bt" if "blueshark" in lower or "hc-05" in lower or "rdv4" in lower or "proxmark3" in lower or "pm3" in lower else "unknown"
        )
        devices.append(BluetoothDevice(address, name, kind, address in paired))
    return devices


def discover_bluetooth(timeout: float = 5) -> list[BluetoothDevice]:
    """List devices already known to BlueZ; active scanning is a UI action."""
    try:
        found = subprocess.run(["bluetoothctl", "devices"], capture_output=True, text=True, timeout=timeout, check=False)
        paired = subprocess.run(["bluetoothctl", "devices", "Paired"], capture_output=True, text=True, timeout=timeout, check=False)
        if paired.returncode:
            paired = subprocess.run(["bluetoothctl", "paired-devices"], capture_output=True, text=True, timeout=timeout, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    return _parse_bluetooth_devices(found.stdout, paired.stdout)


def validate_endpoint(text: str) -> str:
    """Validate a port accepted by the upstream client's ``-p`` option.

    Supported forms are a Linux USB serial path, BlueShark ``bt:`` address,
    PM5 ``ble:`` address, or PM5 Wi-Fi ``tcp:host:port``/``udp:host:port``.  No DNS lookup,
    pairing, or device access occurs here.
    """
    if not isinstance(text, str) or not text or text != text.strip() or "\x00" in text:
        raise ValueError("Enter a USB device path or a bt:, ble:, tcp:, or udp: endpoint")
    if text.startswith("/dev/"):
        if re.fullmatch(r"/dev/(?:tty(?:ACM|USB)\d+|rfcomm\d+|serial/by-id/[A-Za-z0-9_.:+-]+)", text):
            return text
        raise ValueError("Port must be a supported /dev serial path")
    scheme, sep, address = text.partition(":")
    if not sep:
        raise ValueError("Enter a USB device path or a bt:, ble:, tcp:, or udp: endpoint")
    if scheme in ("bt", "ble"):
        if not _MAC.fullmatch(address):
            raise ValueError(f"{scheme}: needs a six-byte Bluetooth address")
        return f"{scheme}:{address.upper()}"
    if scheme in ("tcp", "udp"):
        host, sep, port_text = address.rpartition(":")
        if not sep:
            host, port_text = address, "18888"
        if not host or not port_text.isdecimal():
            raise ValueError(f"{scheme.upper()} endpoint must be {scheme}:host[:port]")
        port = int(port_text)
        if port < 1 or port > 65535:
            raise ValueError(f"{scheme.upper()} port must be between 1 and 65535")
        if len(host) > 253 or any(not _HOST_LABEL.fullmatch(label) for label in host.split(".")):
            raise ValueError(f"{scheme.upper()} host must be a DNS name or IPv4 address")
        return f"{scheme}:{host}:{port}"
    raise ValueError("Supported endpoints start with bt:, ble:, tcp:, or udp:")


def find_client() -> Path | None:
    """Find the upstream launcher/client installed on the Cardputer Zero.

    An explicit PMZERO_PM3_BIN override takes priority.  The bundled upstream
    binary is preferred over a system client because it keeps its matching
    command resources and libraries nearby.  The repo-root ``pm3`` helper can
    change device-node permissions during discovery, so prefer the direct
    ``client/proxmark3`` binary when both exist.
    """
    explicit = os.environ.get("PM0_PM3_BIN", os.environ.get("PMZERO_PM3_BIN"))
    if explicit is not None:
        path = Path(explicit).expanduser()
        return path if _executable(path) else None
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    candidates = [
        data_home / "pm0" / "client" / "current" / "client" / "proxmark3",
        Path("/usr/share/APPLaunch/apps/pm0/upstream/current/client/proxmark3"),
        data_home / "pm-zero" / "client" / "current" / "client" / "proxmark3",
        Path("/opt/pm-zero/proxmark3/client/proxmark3"),
    ]
    for name in ("proxmark3",):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found))
    return next((path for path in candidates if _executable(path)), None)


def _executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _display_output(raw: bytes, truncated: bool) -> str:
    value = raw.decode("utf-8", errors="replace")
    value = _ANSI_ESCAPE.sub("", value)
    value = "".join(ch for ch in value if ch in "\n\r\t" or ch >= " ")
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if truncated:
        value = "[Earlier output omitted]\n" + value
    return value


def run_command(
    client: Path | str,
    port: str,
    command: str,
    timeout: float = 90,
) -> CommandResult:
    """Run one upstream ``-c`` session with bounded captured output.

    The caller can run this blocking function in a background thread so the
    display remains responsive.  ``timeout`` stops a hung client process and
    its child processes on Linux.  It does not terminate an in-progress RF
    operation in device firmware.
    """
    port = validate_endpoint(port)
    if not isinstance(command, str) or not command.strip() or "\x00" in command or "\n" in command or "\r" in command:
        raise ValueError("Enter one Proxmark command on a single line")
    if not 0 < timeout <= 3600:
        raise ValueError("Timeout must be between 0 and 3600 seconds")
    client_path = Path(client)
    if not _executable(client_path):
        raise FileNotFoundError(f"Proxmark client is missing or not executable: {client_path}")

    argv = [str(client_path), "-p", port, "-f", "--incognito", "-c", command]
    workdir = client_path.parent.parent if client_path.parent.name == "client" else client_path.parent
    proc = subprocess.Popen(
        argv,
        cwd=str(workdir),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=(os.name == "posix"),
    )
    assert proc.stdout is not None
    output = bytearray()
    truncated = False

    def read_output() -> None:
        nonlocal truncated
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            output.extend(chunk)
            if len(output) > MAX_OUTPUT_BYTES:
                del output[:len(output) - MAX_OUTPUT_BYTES]
                truncated = True

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        else:
            proc.kill()
        proc.wait()
    reader.join(timeout=2)
    proc.stdout.close()
    return CommandResult(_display_output(bytes(output), truncated), proc.returncode, timed_out)
