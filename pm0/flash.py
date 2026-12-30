"""Guided firmware flashing through the pinned upstream Proxmark client.

No firmware bytes are generated here. Each image and the client come from a
single verified PM0 bundle, with the upstream client retaining its own ELF
platform/range checks and interactive confirmations.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import re
from pathlib import Path
import struct
import subprocess
import time
from typing import Callable

from .backend import probe_usb_identity, usb_access, validate_endpoint
from .flash_process import DetachedFlashSession
from .terminal import ProcessSession
from .updater import BundleError, BundleInfo, LEGACY_RDV4_PROBE, MANIFEST, load_manifest


MODELS = ("rdv4", "pm5", "pm3generic")
MODES = ("bootrom", "fullimage", "both")
EVIDENCE_MAX_AGE = 300.0
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_MODEL_LINE = re.compile(r"(?:device|firmware|platform)\s*\.{2,}\s*([^\r\n]+)", re.I)
_PM5_UID_LINE = re.compile(
    r"^\s*(?:\[[^\]\r\n]+\]\s*)?--=\s*Processor Unique ID:\s*0x([0-9a-f]{24})\s*$", re.I
)
_RDV4_SIGNATURE_OK = re.compile(r"^\s*(?:\[[^\]]+\]\s*)?Signature\.{2,}\s*\(\s*ok\s*\)\s*$", re.I | re.M)
_RDV4_GENUINE = re.compile(r"\bGenuine Proxmark3 RDV4 signature detected\b", re.I)
_BOOTLOADER_CAPACITY = re.compile(
    r"^PM0_BOOTLOADER_PROBE mode=bootrom flags=0x([0-9a-fA-F]{8}) "
    r"chiptype=(unknown|0) chiptype_observed=([01]) "
    r"chipinfo=0x([0-9a-fA-F]{8}) flash_kib=(\d+) "
    r"bl_version=(\d+)\.(\d+)\.(\d+) bl_major=(\d+) supports_512k=1$"
)
# The upstream CLI's connection countdown can end on the same line as our
# machine-readable reply (for example, ``\r[\]  60PM0_BOOTLOADER_PROBE``).
# Accept only that exact bounded spinner/countdown prefix, never arbitrary
# text before the marker.
_BOOTLOADER_PROGRESS_PREFIX = re.compile(
    r"^\[[|/\\-]\]\s{1,4}(?:[0-9]|[1-5][0-9]|60)(?=PM0_BOOTLOADER_PROBE )"
)
_BWM_UNKNOWN_RESULT = "No confirmation from BWM after the upload. The update result is unknown."
_FLASH_CONTINUE_PROMPT = "Press ENTER to continue or CTRL-C to cancel..."


class FlashError(RuntimeError):
    """A flash plan is unsafe or a flash step failed."""


@dataclass(frozen=True)
class DeviceEvidence:
    """A recent live ``hw version`` response from the selected endpoint."""

    model: str
    port: str
    observed_at: float
    version_output: str
    usb_product: str | None = None
    usb_serial: str | None = None
    usb_generation: str | None = None
    probe_kind: str = "current"
    probe_binary_sha256: str | None = None
    legacy_signature_output: str | None = None
    processor_uid: str | None = None


@dataclass(frozen=True)
class BootloaderEvidence:
    """USB identity observed after a requested bootloader reconnect.

    USB descriptors do not prove bootloader mode. The upstream flasher makes
    the final protocol check before writing an image.
    """

    port: str
    observed_at: float
    product: str
    serial: str | None
    model_hint: str
    usb_generation: str | None = None


@dataclass(frozen=True)
class BootloaderCapacity:
    """Read-only bootrom version and chip capacity, from the pinned client."""

    port: str
    observed_at: float
    version: str
    major: int
    flash_kib: int
    flags: int
    chipinfo: int
    chiptype_observed: bool


@dataclass(frozen=True)
class BwmStatus:
    """Fresh PM5 battery telemetry from the selected live endpoint."""

    port: str
    observed_at: float
    charge_percent: int
    output: str


@dataclass(frozen=True)
class FlashStep:
    label: str
    argv: tuple[str, ...]
    image: Path
    image_sha256: str


@dataclass(frozen=True)
class FlashPlan:
    bundle: BundleInfo
    model: str
    port: str
    mode: str
    steps: tuple[FlashStep, ...]
    evidence: DeviceEvidence
    first_flash: bool
    instructions: tuple[str, ...]
    usb_generation: str | None = None
    bootloader_capacity: BootloaderCapacity | None = None

    @property
    def legacy_fullimage(self) -> bool:
        return (self.model == "rdv4" and self.mode == "fullimage"
                and self.evidence.probe_kind == "legacy_rdv4_v7")


@dataclass(frozen=True)
class FlashStartCheck:
    plan: FlashPlan
    needs_same_device_confirmation: bool
    usb_product: str | None = None
    usb_serial: str | None = None
    usb_generation: str | None = None


@dataclass(frozen=True)
class FlashEvent:
    kind: str
    text: str = ""
    step: str | None = None
    returncode: int | None = None


@dataclass(frozen=True)
class FlashVerification:
    model: str
    port: str
    version_output: str
    status_output: str
    revision_match: bool | None
    bootrom_match: bool | None = None
    os_match: bool | None = None
    fpga_match: bool | None = None
    bwm_match: bool | None = None
    bwm_deferred: bool = False
    complete: bool = False


def _embedded_image_version(image: Path, model: str) -> str | None:
    """Read the exact version record embedded in a verified upstream ELF.

    The 9-character ``armsrc`` suffix is a hash of source files, not the Git
    commit SHA. A tag name or commit prefix alone cannot prove the installed
    firmware matches the image PM0 selected. The packed record layout is from
    upstream ``include/common.h``; ambiguous or missing records stay unproved.
    """
    try:
        contents = image.read_bytes()
    except OSError:
        return None
    magic = b"PM5V" if model == "pm5" else b"PM3V"
    versions: set[str] = set()
    offset = 0
    while (offset := contents.find(magic, offset)) >= 0:
        record = contents[offset:offset + 97]
        offset += len(magic)
        if len(record) != 97 or record[4:6] != b"\x01\x01" or record[6] not in (0, 1, 2):
            continue
        fields = (record[7:57], record[57:87], record[87:97])
        if any(b"\0" not in field for field in fields):
            continue
        try:
            gitversion, buildtime, fingerprint = (
                field.split(b"\0", 1)[0].decode("ascii") for field in fields)
        except UnicodeDecodeError:
            continue
        if (not gitversion or not gitversion.isprintable()
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", buildtime)
                or not re.fullmatch(r"[0-9a-f]{9}", fingerprint)):
            continue
        suffix = "-unclean" if record[6] == 0 else "-suspect" if record[6] == 2 else ""
        versions.add(f"{gitversion}{suffix} {buildtime} {fingerprint}")
    return next(iter(versions)) if len(versions) == 1 else None


def _component_revision_match(output: str, bundle: BundleInfo, model: str,
                              label: str) -> bool | None:
    key = "bootrom" if label.lower() == "bootrom" else "fullimage"
    image = bundle.path / bundle.manifest["profiles"][model][key]
    expected = _embedded_image_version(image, model)
    line = next((match.group(1).strip() for raw in output.splitlines()
                 if (match := re.match(rf"^\s*{label}\.{{2,}}\s+(.+)$", raw, re.I))), None)
    return None if expected is None or line is None else line == expected


def _revision_match(output: str, bundle: BundleInfo, model: str, mode: str) -> bool | None:
    labels = ("Bootrom", "OS") if mode == "both" else (("Bootrom",) if mode == "bootrom" else ("OS",))
    matches = [_component_revision_match(output, bundle, model, label) for label in labels]
    return None if None in matches else all(matches)


def _pm5_fpga_match(version_output: str) -> bool | None:
    """Read upstream's FPGA usercode comparison against bundled fpga_pm5.bin."""
    line = next((line for line in version_output.splitlines()
                 if re.match(r"^\s*(?:Usercode\.{2,}\s+|FPGA\.{2,}\s+usercode\s+)",
                             line, re.I)), None)
    if line is None:
        return None
    if re.search(r"\(\s*ok\s*\)", line, re.I):
        return True
    if re.search(r"\(\s*outdated\s*\)", line, re.I):
        return False
    return None


def _bwm_revision_match(image: Path, status_output: str) -> bool | None:
    """Compare the ESP image descriptor with the BWM version in ``hw status``.

    Upstream stores the image version at 0x30 and allows the running ESP to
    report either that full version or just its Git hash after ``-g``.
    """
    try:
        with image.open("rb") as handle:
            header = handle.read(0x50)
    except OSError:
        return None
    if (len(header) < 0x50 or header[0] != 0xE9
            or int.from_bytes(header[0x0C:0x0E], "little") != 0x000C
            or int.from_bytes(header[0x20:0x24], "little") != 0xABCD5432):
        return None
    try:
        expected = header[0x30:0x50].split(b"\0", 1)[0].decode("ascii")
    except UnicodeDecodeError:
        return None
    if not expected or not expected.isprintable():
        return None

    in_bwm = False
    running = None
    for raw_line in status_output.splitlines():
        line = re.sub(r"^\s*\[[^\]\r\n]+\]\s?", "", raw_line)
        if line.strip() == "BWM":
            in_bwm = True
            continue
        if in_bwm:
            match = re.match(r"^\s+Firmware\.{2,}\s+([A-Za-z0-9._+-]+)", line, re.I)
            if match:
                running = match.group(1)
                break
            if line and not line[0].isspace():
                break
    if not running or running.lower() == "unknown":
        return None
    return running == expected or expected.endswith("-g" + running)


def _rdv4_fullimage_flash_span(image: Path) -> tuple[int, int]:
    """Check ARM ELF flash segments cannot overlap the RDV4 bootrom.

    The upstream flasher performs its own ELF and address checks. This extra
    guard applies only to the legacy fullimage-only migration, where preserving
    the existing bootrom is the reason for choosing this mode.
    """
    try:
        data = image.read_bytes()
    except OSError as exc:
        raise FlashError(f"RDV4 fullimage cannot be read: {exc}") from exc
    if (len(data) < 52 or data[:7] != b"\x7fELF\x01\x01\x01"
            or struct.unpack_from("<H", data, 18)[0] != 40):
        raise FlashError("RDV4 fullimage is not a 32-bit little-endian ARM ELF")
    header_offset = struct.unpack_from("<I", data, 28)[0]
    entry_size, count = struct.unpack_from("<HH", data, 42)
    if entry_size < 32 or count == 0 or header_offset + entry_size * count > len(data):
        raise FlashError("RDV4 fullimage program headers are invalid")
    flash_spans: list[tuple[int, int]] = []
    for index in range(count):
        kind, file_offset, _, address, file_size, memory_size, _, _ = struct.unpack_from(
            "<IIIIIIII", data, header_offset + index * entry_size)
        if kind != 1:
            continue
        end = address + file_size
        memory_end = address + memory_size
        if (memory_size < file_size or memory_end > 0xFFFFFFFF
                or (file_size > 0 and file_offset + file_size > len(data))):
            raise FlashError("RDV4 fullimage contains an invalid load segment")
        if 0x100000 <= address < 0x180000:
            if address < 0x102000 or memory_end > 0x180000:
                raise FlashError("RDV4 fullimage overlaps bootrom or exceeds 512 KiB flash")
            if file_size > 0:
                flash_spans.append((address, end))
        elif not (0x200000 <= address and memory_end <= 0x210000):
            raise FlashError("RDV4 fullimage contains an unexpected load segment")
    if not flash_spans:
        raise FlashError("RDV4 fullimage has no flash load segment")
    span = min(start for start, _ in flash_spans), max(end for _, end in flash_spans)
    if span[0] != 0x102000 or span[1] <= 0x140000:
        raise FlashError("RDV4 fullimage does not cover the reviewed 512 KiB OS flash layout")
    return span


def parse_version_output(output: str, port: str, *, observed_at: float | None = None,
                         usb_product: str | None = None,
                         usb_serial: str | None = None,
                         usb_generation: str | None = None) -> DeviceEvidence:
    """Identify firmware platform only from a successful live version reply.

    USB VID:PID and product strings are hints, never sufficient evidence for
    selecting a firmware image. Older firmware without an unambiguous model
    line requires recovery outside this guided flow.
    """
    clean = _ANSI.sub("", output)
    lines = [m.group(1).upper() for m in _MODEL_LINE.finditer(clean)]
    tokens = " ".join(lines)
    found: set[str] = set()
    if re.search(r"\b(?:PM5|PROXMARK\s*5)\b", tokens):
        found.add("pm5")
    if re.search(r"\b(?:PM3\s*RDV4(?:\.0?1)?|PROXMARK\s*3\s*RDV4(?:\.0?1)?|PM3RDV4|RDV4(?:\.0?1)?)\b", tokens):
        found.add("rdv4")
    if re.search(r"\b(?:PM3\s*GENERIC|PROXMARK\s*3\s*GENERIC|PM3GENERIC|GENERIC)\b", tokens):
        found.add("pm3generic")
    if len(found) != 1:
        raise FlashError("Live hw version did not identify exactly one supported firmware platform")
    model = found.pop()
    # PM5's AT32F437 reports its factory 96-bit UID through RRG hw version.
    # It lets a wireless flash bind later probes to the same physical mainchip
    # even when a BLE address or DNS name remains unchanged.
    uid_lines = [_PM5_UID_LINE.fullmatch(line) for line in clean.splitlines()]
    uids = [match.group(1).upper() for match in uid_lines if match is not None]
    processor_uid = (uids[0] if model == "pm5" and len(uids) == 1
                     and uids[0] != "0" * 24 else None)
    return DeviceEvidence(model, validate_endpoint(port), time.time() if observed_at is None else observed_at,
                          clean, usb_product, usb_serial, usb_generation,
                          processor_uid=processor_uid)


def usb_enumeration_generation(port: str | Path, sysfs_root: Path = Path("/sys")) -> str | None:
    """Identify one Linux USB enumeration using bus and device numbers.

    The product/serial descriptors can remain identical in normal firmware and
    bootrom. ``devnum`` changes when Linux sees a new USB device instance. A
    missing sysfs attribute leaves reconnect evidence unknown, not verified.
    """
    tty = Path(port).resolve().name
    if not re.fullmatch(r"tty(?:ACM|USB)\d+", tty):
        return None
    node = (Path(sysfs_root) / "class" / "tty" / tty / "device").resolve()
    for parent in (node, *list(node.parents)[:8]):
        try:
            vendor = (parent / "idVendor").read_text(encoding="ascii").strip().lower()
            product = (parent / "idProduct").read_text(encoding="ascii").strip().lower()
            bus = (parent / "busnum").read_text(encoding="ascii").strip()
            device = (parent / "devnum").read_text(encoding="ascii").strip()
        except (OSError, UnicodeError):
            continue
        if (re.fullmatch(r"[0-9a-f]{4}", vendor)
                and re.fullmatch(r"[0-9a-f]{4}", product)
                and bus.isdecimal() and device.isdecimal()):
            return f"{parent.resolve()}|{vendor}:{product}|{int(bus)}:{int(device)}"
    return None


def requires_same_device_confirmation(previous_generation: str | None,
                                      bootloader: BootloaderEvidence) -> bool:
    """Reject an unchanged USB instance; seek human confirmation if unknown.

    A changed enumeration proves a reconnect, not bootloader mode or physical
    identity. Model/serial checks and the upstream flasher remain separate.
    """
    current = bootloader.usb_generation
    if previous_generation is None or current is None:
        return True
    if previous_generation == current:
        raise FlashError("USB enumeration has not changed; disconnect and reconnect the Proxmark before flashing")
    return False


def _require_stable_usb_probe(before, before_generation: str | None,
                              after, after_generation: str | None) -> None:
    """Do not attach a live response to descriptors from a new USB device."""
    for field in ("vendor_id", "product_id", "serial"):
        old, new = getattr(before, field, None), getattr(after, field, None)
        if old != new:
            raise FlashError("USB identity changed during live device probe")
    if before_generation != after_generation:
        raise FlashError("USB identity changed during live device probe")


def probe_device(client: Path, port: str, *, timeout: float = 20.0,
                 legacy_rdv4_bundle: BundleInfo | None = None,
                 runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> DeviceEvidence:
    """Get live platform evidence; v7 fallback is read-only and RDV4-only.

    The legacy binary is never used to flash. Callers must obtain it from the
    exact verified bundle, and :func:`prepare_flash` checks its bundle hash.
    """
    client = Path(client).resolve()
    if not client.is_file():
        raise FlashError(f"Proxmark client is missing: {client}")
    port = validate_endpoint(port)
    usb_port = _transport(port) == "usb"
    before_usb = probe_usb_identity(port) if usb_port else None
    before_generation = usb_enumeration_generation(port) if usb_port else None
    try:
        result = runner([str(client), "--port", port, "--command", "hw version"],
                        cwd=client.parent.parent, capture_output=True, text=True,
                        timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FlashError(f"Live device probe failed: {exc}") from exc
    first_usb = probe_usb_identity(port) if usb_port else None
    first_generation = usb_enumeration_generation(port) if usb_port else None
    if usb_port:
        _require_stable_usb_probe(before_usb, before_generation, first_usb, first_generation)
    probe_kind = "current"
    binary_sha256 = None
    original_usb = None
    original_generation = None
    legacy = None
    if result.returncode != 0:
        failure = result.stdout + "\n" + result.stderr
        old_v7 = re.search(r"Capabilities structure version.*?\(v7\s*!=\s*v\d+\)",
                           failure, re.I | re.S)
        if not old_v7:
            raise FlashError("Upstream client could not complete hw version on the selected endpoint")
        if legacy_rdv4_bundle is None:
            raise FlashError("Device reports legacy v7 firmware; activate a verified PM0 bundle with the RDV4 v7 read-only probe before flashing")
        try:
            verified = load_manifest(legacy_rdv4_bundle.path, verify_files=True,
                                     expected_sha=legacy_rdv4_bundle.sha)
        except BundleError as exc:
            raise FlashError(f"Legacy RDV4 read-only probe bundle failed verification: {exc}") from exc
        if (verified.manifest != legacy_rdv4_bundle.manifest
                or verified.client.resolve() != client
                or verified.legacy_rdv4_probe is None):
            raise FlashError("Legacy RDV4 probe is not from the selected verified client bundle")
        legacy = verified.legacy_rdv4_probe.resolve()
        if _transport(port) != "usb":
            raise FlashError("Legacy RDV4 migration requires a direct USB endpoint")
        original_usb = first_usb
        original_generation = first_generation
        legacy_argv = [str(legacy), "--port", port, "--command", "hw version"]
        for attempt in range(2):
            try:
                result = runner(legacy_argv, cwd=legacy.parent, capture_output=True,
                                text=True, timeout=timeout, check=False)
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise FlashError(f"Legacy RDV4 read-only identity probe failed: {exc}") from exc
            if result.returncode == 0:
                break
            if attempt == 0:
                # The older client can lose the first USB-CDC handoff after
                # the current client closes. Retry only this read-only query,
                # and only while the original serial and enumeration persist.
                if (original_usb is None or not original_usb.serial
                        or original_generation is None):
                    raise FlashError("Legacy RDV4 retry requires a stable USB serial and enumeration")
                interim_usb = probe_usb_identity(port)
                interim_generation = usb_enumeration_generation(port)
                _require_stable_usb_probe(original_usb, original_generation,
                                          interim_usb, interim_generation)
                time.sleep(1.0)
                retry_usb = probe_usb_identity(port)
                retry_generation = usb_enumeration_generation(port)
                _require_stable_usb_probe(original_usb, original_generation,
                                          retry_usb, retry_generation)
        if result.returncode != 0:
            raise FlashError("Legacy RDV4 read-only client could not complete hw version")
        with legacy.open("rb") as handle:
            digest = hashlib.sha256()
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
            binary_sha256 = digest.hexdigest()
        probe_kind = "legacy_rdv4_v7"
    usb = probe_usb_identity(port) if legacy is not None else first_usb
    generation = usb_enumeration_generation(port) if legacy is not None else first_generation
    if legacy is not None:
        _require_stable_usb_probe(original_usb, original_generation, usb, generation)
    evidence = parse_version_output(result.stdout + "\n" + result.stderr, port,
                                    usb_product=usb.product if usb else None,
                                    usb_serial=usb.serial if usb else None,
                                    usb_generation=generation)
    if probe_kind != "current" and evidence.model != "rdv4":
        raise FlashError("Legacy v7 client did not identify RDV4 hardware; flashing remains blocked")
    signature_output = None
    if legacy is not None:
        try:
            signature = runner([str(legacy), "--port", port, "--command", "mem info"],
                               cwd=legacy.parent, capture_output=True, text=True,
                               timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FlashError(f"Legacy RDV4 read-only signature check failed: {exc}") from exc
        signature_output = _ANSI.sub("", signature.stdout + "\n" + signature.stderr)
        if (signature.returncode != 0 or not _RDV4_SIGNATURE_OK.search(signature_output)
                or not _RDV4_GENUINE.search(signature_output)):
            raise FlashError("Legacy RDV4 external-flash signature could not be verified; flashing remains blocked")
        newer_usb = probe_usb_identity(port)
        newer_generation = usb_enumeration_generation(port)
        _require_stable_usb_probe(usb, generation, newer_usb, newer_generation)
        evidence = replace(evidence, usb_product=newer_usb.product,
                           usb_serial=newer_usb.serial, usb_generation=newer_generation)
    return replace(evidence, probe_kind=probe_kind, probe_binary_sha256=binary_sha256,
                   legacy_signature_output=signature_output)


def probe_bwm_status(client: Path, port: str, *, timeout: float = 20.0,
                     runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> BwmStatus:
    """Read battery charge before the separate PM5 BWM module upgrade."""
    client = Path(client).resolve()
    port = validate_endpoint(port)
    try:
        result = runner([str(client), "--port", port, "--command", "hw status"],
                        cwd=client.parent.parent, capture_output=True, text=True,
                        timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FlashError(f"Live PM5 battery check failed: {exc}") from exc
    if result.returncode != 0:
        raise FlashError("Upstream client could not complete hw status")
    output = _ANSI.sub("", result.stdout + "\n" + result.stderr)
    match = re.search(r"Charge\s*\.{2,}\s*(\d{1,3})\s*%", output, re.I)
    if not match or int(match.group(1)) > 100:
        raise FlashError("PM5 battery charge was not present in hw status")
    return BwmStatus(port, time.time(), int(match.group(1)), output)


def _transport(port: str) -> str:
    if port.startswith("/dev/"):
        name = Path(port).resolve().name
        return "bt" if name.startswith("rfcomm") else "usb"
    return port.partition(":")[0]


def _preflight_port(port: str) -> None:
    if _transport(port) == "usb":
        status = usb_access(port)
        if not status.readable or not status.writable:
            raise FlashError(status.detail)
        identity = probe_usb_identity(port)
        if not identity.product or not re.search(r"proxmark|\bpm[35]\b|rdv4", identity.product, re.I):
            raise FlashError("USB product identity is not a Proxmark; a serial Bluetooth adapter cannot flash firmware")


def probe_bootloader(port: str) -> BootloaderEvidence:
    """Check USB identity after a requested reconnect.

    The normal firmware and bootrom share USB descriptors. This does not prove
    bootloader mode; the upstream flasher checks its protocol before writing.
    """
    port = validate_endpoint(port)
    if _transport(port) != "usb":
        raise FlashError("Bootloader reconnection must use USB")
    _preflight_port(port)
    identity = probe_usb_identity(port)
    product = identity.product or ""
    if not re.search(r"proxmark|\bpm[35]\b|rdv4", product, re.I):
        raise FlashError("USB bootloader product identity could not be verified")
    return BootloaderEvidence(port, time.time(), product, identity.serial, identity.model_hint,
                              usb_enumeration_generation(port))


def probe_bootloader_capacity(client: Path, port: str, *, timeout: float = 20.0,
                              runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run) -> BootloaderCapacity:
    """Read the bootrom's version and chip size without starting a flash.

    This uses PM0's reviewed extension to the exact pinned upstream client.
    Its output is accepted only when it proves bootrom mode and 512 KiB support.
    """
    client = Path(client).resolve()
    port = validate_endpoint(port)
    if not client.is_file() or _transport(port) != "usb":
        raise FlashError("A verified USB Proxmark client is required for the bootloader capacity check")
    try:
        result = runner([str(client), "--port", port, "--bootloader-version"],
                        cwd=client.parent.parent, capture_output=True, text=True,
                        timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FlashError(f"Read-only bootloader capacity check failed: {exc}") from exc
    if result.returncode != 0:
        raise FlashError("Bootloader version or 512 KiB chip capacity could not be proved")
    lines = _ANSI.sub("", result.stdout + "\n" + result.stderr).splitlines()
    matches = []
    for line in lines:
        candidate = line.strip()
        progress = _BOOTLOADER_PROGRESS_PREFIX.match(candidate)
        if progress:
            candidate = candidate[progress.end():]
        match = _BOOTLOADER_CAPACITY.fullmatch(candidate)
        if match:
            matches.append(match)
    if len(matches) != 1:
        raise FlashError("Bootloader version and 512 KiB capacity report was missing or ambiguous")
    flags, chiptype, chiptype_observed, chipinfo, flash_kib, major, minor, patch, repeated_major = matches[0].groups()
    raw_flags = int(flags, 16)
    if (int(major) < 1 or int(major) != int(repeated_major)
            or (raw_flags & 0x74) != 0x74 or (raw_flags & 0x08) != 0
            or (chiptype, chiptype_observed) not in (("unknown", "0"), ("0", "1"))
            or bool(raw_flags & 0x100) != (chiptype_observed == "1")
            or int(flash_kib) != 512 or ((int(chipinfo, 16) & 0xF00) >> 8) != 10):
        raise FlashError("Bootloader does not prove 512 KiB fullimage support")
    return BootloaderCapacity(port, time.time(), f"{major}.{minor}.{patch}", int(major),
                              int(flash_kib), raw_flags, int(chipinfo, 16),
                              chiptype_observed == "1")


def prepare_flash(bundle_root: Path, model: str, port: str, mode: str,
                  evidence: DeviceEvidence, *, first_flash: bool = False,
                  now: float | None = None, check_access: bool = True) -> FlashPlan:
    """Build a flash plan without opening the device or writing firmware.

    ``evidence`` must come from ``probe_device`` on this endpoint. A first PM5
    flash always uses USB. The BlueShark link is for commands, not flashing.
    """
    if model not in MODELS:
        raise FlashError(f"Unsupported firmware profile: {model}")
    if mode not in MODES:
        raise FlashError(f"Unsupported flash mode: {mode}")
    try:
        port = validate_endpoint(port)
    except ValueError as exc:
        raise FlashError(str(exc)) from exc
    if not isinstance(evidence, DeviceEvidence) or evidence.model != model or evidence.port != port:
        raise FlashError("The selected profile must match a live version probe of this endpoint")
    age = (time.time() if now is None else now) - evidence.observed_at
    if age < 0 or age > EVIDENCE_MAX_AGE:
        raise FlashError("The device version probe is stale; probe the connected device again")
    if not evidence.version_output:
        raise FlashError("No live device version response was recorded")
    if evidence.probe_kind == "legacy_rdv4_v7":
        if model != "rdv4":
            raise FlashError("The legacy v7 identity probe only authorizes an RDV4 profile")
        if mode not in ("both", "fullimage"):
            raise FlashError("Legacy v7 RDV4 migration requires a guided fullimage or bootrom + fullimage plan")
        if (not evidence.legacy_signature_output
                or not _RDV4_SIGNATURE_OK.search(evidence.legacy_signature_output)
                or not _RDV4_GENUINE.search(evidence.legacy_signature_output)):
            raise FlashError("A genuine RDV4 external-flash signature is required for legacy migration")
    elif evidence.probe_kind != "current":
        raise FlashError("Unknown device identity probe source")
    transport = _transport(port)
    if model != "pm5" and transport != "usb":
        raise FlashError("RDV4 and generic Proxmark3 flashing requires USB")
    if model == "pm5":
        if transport == "bt":
            raise FlashError("PM5 BWM uses ble:, tcp:, or udp:, not BlueShark bt:")
        if transport not in ("usb", "ble", "tcp", "udp"):
            raise FlashError("Unsupported PM5 flash transport")
        if first_flash and transport != "usb":
            raise FlashError("The first PM5 bootrom and fullimage flash must use USB")
    if mode in ("bootrom", "both") and transport != "usb":
        raise FlashError("Bootrom flashing requires USB")
    if model == "pm5" and transport != "usb" and not evidence.processor_uid:
        raise FlashError("Wireless PM5 flashing requires its 96-bit Processor Unique ID in hw version; use USB if this firmware does not report it")
    if check_access:
        _preflight_port(port)
    try:
        bundle = load_manifest(Path(bundle_root), verify_files=True)
    except BundleError as exc:
        raise FlashError(f"Firmware bundle verification failed: {exc}") from exc
    if not bundle.client.is_file():
        raise FlashError("Pinned upstream Proxmark client is missing")
    if evidence.probe_kind == "legacy_rdv4_v7":
        if (bundle.legacy_rdv4_probe is None
                or evidence.probe_binary_sha256 != bundle.manifest["files"].get(LEGACY_RDV4_PROBE)):
            raise FlashError("Legacy RDV4 identity was not read with this verified bundle")
        if mode == "fullimage":
            if bundle.manifest["features"].get("rdv4_bootloader_probe") is not True:
                raise FlashError("This verified bundle cannot prove the RDV4 bootloader's 512 KiB capacity; use a newer PM0 bundle")
            _rdv4_fullimage_flash_span(bundle.path / bundle.manifest["profiles"]["rdv4"]["fullimage"])
    profiles = bundle.manifest["profiles"]
    profile = profiles[model]
    if model == "pm5" and mode in ("bootrom", "both"):
        recovery = profile.get("recovery")
        if not recovery or recovery not in bundle.manifest["files"]:
            raise FlashError("PM5 bootrom flashing requires the matching verified DFU recovery image in this bundle")
    pm5_profile = profiles["pm5"]
    features = bundle.manifest["features"]
    bwm_available = bool(pm5_profile.get("bwm"))
    # Bundles made before this capability was recorded all included the BWM
    # image and used the master client, which supports --no-bwm.
    no_bwm_flag = features.get("pm5_no_bwm_flash_flag", bwm_available)
    names = ("bootrom", "fullimage") if mode == "both" else (mode,)
    steps = []
    for name in names:
        relative = profile[name]
        image = bundle.path / relative
        args = [str(bundle.client), "--port", port, "--flash"]
        if name == "bootrom":
            args.append("--unlock-bootloader")
        if model == "pm5" and name == "fullimage" and no_bwm_flag:
            # Newer upstream clients may auto-upgrade an older BWM. Keep BWM
            # writes in PM0's separate battery-checked action. The stable
            # v4.23346 flasher has no --no-bwm option or bundled BWM image.
            args.append("--no-bwm")
        args.extend(("--image", str(image)))
        steps.append(FlashStep(name, tuple(args), image, bundle.manifest["files"][relative]))
    instructions = [
        "Disconnect other Proxmark devices and keep this device powered throughout flashing.",
        "Do not update PM0 or its system package until flashing and verification finish.",
    ]
    if evidence.probe_kind == "legacy_rdv4_v7":
        instructions.append("The RDV4 uses older v7 firmware. Its live model and genuine flash signature were read with the bundle's pinned legacy client; the latest client and images perform the flash.")
        if mode == "fullimage":
            instructions.append("This updates the OS fullimage only. The existing bootrom is kept unchanged.")
            instructions.append("After entering bootloader mode, PM0 must read version 1.x and a 512 KiB chip before any write. An unsupported loader blocks this plan.")
            instructions.append("The upstream flasher may advise updating the older bootloader; this OS-only plan does not write it.")
        if mode in ("bootrom", "both"):
            instructions.append("Arrange a working RDV4 JTAG recovery path before writing its bootrom.")
        instructions.append("Unplug USB; hold the RDV4 button while reconnecting. Keep it held during flashing if the red LED pattern disappears when released.")
    if model == "pm5" and first_flash:
        instructions.append("Remove the BWM and battery; use the USB port beside the yellow button.")
        if mode == "both":
            instructions.append("Keep the BWM and battery removed through fullimage.")
            if bwm_available:
                instructions.append("PM0 disables automatic BWM upgrade for this first setup.")
                instructions.append("After main firmware verification, reinstall the BWM and battery, charge above 50%, then run the separate BWM upgrade.")
            else:
                instructions.append("The selected bundle has no BWM image. After main firmware verification, reinstall the BWM and battery; use a master bundle that includes the image for a separate guided BWM upgrade.")
    elif model == "pm5" and mode in ("fullimage", "both"):
        if bwm_available:
            instructions.append("Automatic BWM upgrade is disabled. Use the separate BWM action after checking battery charge.")
        else:
            instructions.append("The selected bundle has no BWM image; the module remains unchanged. Use a master bundle that includes the image for a separate guided BWM upgrade.")
    if mode in ("bootrom", "both") or (evidence.probe_kind == "legacy_rdv4_v7" and mode == "fullimage"):
        if model == "pm5":
            instructions.append("Save the bundle's matching PM5 DFU recovery image and verify an external dfu-util recovery host before writing the bootrom.")
            instructions.append("Enter bootloader mode before starting; PM5 requires B and D LEDs lit.")
        elif model == "rdv4":
            instructions.append("Enter RDV4 bootloader mode before starting; the red LEDs should show off/on/off/on.")
        else:
            instructions.append("Enter bootloader mode before starting.")
    if mode == "both":
        instructions.append("After bootrom succeeds, reconnect in bootloader mode before continuing with fullimage.")
    if model == "pm5" and transport != "usb":
        instructions.append("Wireless fullimage is for a PM5 that has already completed its first bootrom and fullimage flash over USB.")
        instructions.append("Keep the BWM charged and in range; if wireless flashing fails, recover over USB.")
    return FlashPlan(bundle, model, port, mode, tuple(steps), evidence, first_flash, tuple(instructions))


def prepare_bwm_upgrade(bundle_root: Path, port: str, evidence: DeviceEvidence,
                        status: BwmStatus, *, now: float | None = None,
                        check_access: bool = True) -> FlashPlan:
    """Plan the ESP32-C2 BWM upgrade separately from PM5 main firmware.

    The first PM5 bootrom/fullimage flash is done with the BWM removed. After
    reconnecting the module and charging the battery, upstream's BWM command
    updates the module from the bundle's matching resource image.
    """
    try:
        port = validate_endpoint(port)
    except ValueError as exc:
        raise FlashError(str(exc)) from exc
    instant = time.time() if now is None else now
    if evidence.model != "pm5" or evidence.port != port or not evidence.version_output:
        raise FlashError("A live matching PM5 version probe is required")
    if status.port != port or not status.output:
        raise FlashError("A live PM5 battery reading from this endpoint is required")
    if not (0 <= instant - evidence.observed_at <= EVIDENCE_MAX_AGE
            and 0 <= instant - status.observed_at <= EVIDENCE_MAX_AGE):
        raise FlashError("PM5 version or battery reading is stale")
    if status.charge_percent < 50:
        raise FlashError("Charge the PM5 battery to at least 50% before upgrading the BWM")
    if _transport(port) not in ("usb", "ble"):
        raise FlashError("Use USB or BLE for a guided BWM module upgrade")
    if _transport(port) == "ble" and not evidence.processor_uid:
        raise FlashError("Wireless BWM upgrade requires the PM5 Processor Unique ID in hw version; use USB if it is unavailable")
    if check_access:
        _preflight_port(port)
    try:
        bundle = load_manifest(Path(bundle_root), verify_files=True)
    except BundleError as exc:
        raise FlashError(f"Firmware bundle verification failed: {exc}") from exc
    relative = bundle.manifest["profiles"]["pm5"].get("bwm")
    if not relative:
        raise FlashError("The selected bundle has no BWM firmware image. Choose a master bundle that includes it for a guided BWM upgrade.")
    image = bundle.path / relative
    command = f"pm5 bwm upgrade -f {relative}"
    step = FlashStep("bwm", (str(bundle.client), "--port", port, "--command", command),
                     image, bundle.manifest["files"][relative])
    instructions = (
        "The BWM must be installed and responding before its ESP32-C2 firmware can be upgraded.",
        "Do not update PM0 or its system package until flashing and verification finish.",
        "Keep the PM5 powered and connected. Afterward reconnect and verify BWM firmware in hw status.",
        "If the result is unknown, check the running BWM version before retrying.",
    )
    return FlashPlan(bundle, "pm5", port, "bwm", (step,), evidence, False, instructions)


def _verified_plan_bundle(plan: FlashPlan) -> BundleInfo:
    """Require the exact reviewed bundle and image paths before a flash step.

    The upstream SHA alone does not identify a PM0 build: a newer PM0 bundle
    can contain different binaries or adaptations for that same source commit.
    """
    try:
        bundle = load_manifest(plan.bundle.path, verify_files=True, expected_sha=plan.bundle.sha)
    except BundleError as exc:
        raise FlashError(f"Firmware bundle changed after preflight: {exc}") from exc
    if bundle.manifest != plan.bundle.manifest or bundle.client.resolve() != plan.bundle.client.resolve():
        raise FlashError("Firmware bundle changed after preflight; review a new flash plan")
    if plan.legacy_fullimage:
        if bundle.manifest["features"].get("rdv4_bootloader_probe") is not True:
            raise FlashError("The selected bundle lacks the reviewed read-only RDV4 bootloader probe")
        _rdv4_fullimage_flash_span(bundle.path / bundle.manifest["profiles"]["rdv4"]["fullimage"])
    profile = bundle.manifest["profiles"]["pm5" if plan.mode == "bwm" else plan.model]
    expected_labels = (("bootrom", "fullimage") if plan.mode == "both" else (plan.mode,))
    if tuple(step.label for step in plan.steps) != expected_labels:
        raise FlashError("Firmware flash steps changed after preflight; review a new flash plan")
    bwm_available = bool(bundle.manifest["profiles"]["pm5"].get("bwm"))
    no_bwm_flag = bundle.manifest["features"].get("pm5_no_bwm_flash_flag", bwm_available)
    for step in plan.steps:
        relative = profile.get(step.label)
        if (not relative or bundle.manifest["files"].get(relative) != step.image_sha256
                or step.image.resolve() != (bundle.path / relative).resolve()):
            raise FlashError("Firmware image changed after preflight; review a new flash plan")
        if step.label == "bwm":
            expected = (str(bundle.client), "--port", plan.evidence.port,
                        "--command", f"pm5 bwm upgrade -f {relative}")
        else:
            args = [str(bundle.client), "--port", plan.evidence.port, "--flash"]
            if step.label == "bootrom":
                args.append("--unlock-bootloader")
            if plan.model == "pm5" and step.label == "fullimage" and no_bwm_flag:
                args.append("--no-bwm")
            args.extend(("--image", str(step.image)))
            expected = tuple(args)
        if step.argv != expected:
            raise FlashError("Firmware flash arguments changed after preflight; review a new flash plan")
    return bundle


def _require_legacy_fullimage_capacity(plan: FlashPlan, *, now: float | None = None) -> BootloaderCapacity:
    """Refuse a v7 fullimage write unless this USB bootrom proved 512 KiB."""
    cap = plan.bootloader_capacity
    instant = time.time() if now is None else now
    if (not plan.legacy_fullimage or cap is None or cap.port != plan.port
            or cap.observed_at <= plan.evidence.observed_at
            or instant < cap.observed_at or instant - cap.observed_at > EVIDENCE_MAX_AGE
            or cap.major < 1 or cap.flash_kib != 512
            or (cap.flags & 0x74) != 0x74 or (cap.flags & 0x08) != 0
            or bool(cap.flags & 0x100) != cap.chiptype_observed
            or ((cap.chipinfo & 0xF00) >> 8) != 10):
        raise FlashError("A fresh read-only 512 KiB bootloader proof is required before the legacy RDV4 fullimage write")
    if (not plan.evidence.usb_serial or not plan.evidence.usb_generation
            or not plan.usb_generation or plan.usb_generation == plan.evidence.usb_generation):
        raise FlashError("The same RDV4 must reconnect with a new USB enumeration before this fullimage write")
    if (len(plan.steps) != 1 or plan.steps[0].label != "fullimage"
            or "--unlock-bootloader" in plan.steps[0].argv):
        raise FlashError("Legacy RDV4 fullimage-only plan must never include a bootrom write")
    return cap


def revalidate_flash_start(plan: FlashPlan, port: str | None = None,
                           *, now: float | None = None) -> FlashStartCheck:
    """Recheck target and every bundle hash just before the first write.

    Bootrom entry can make ``hw version`` unavailable and change the USB node.
    Bootrom plans therefore use the earlier live firmware probe, a fresh USB
    identity check, and changed enumeration evidence when Linux exposes it.
    The upstream flasher checks bootloader readiness before writing. Other
    modes require a fresh live firmware probe.
    """
    if not isinstance(plan, FlashPlan):
        raise FlashError("A prepared flash plan is required")
    try:
        selected = validate_endpoint(port or plan.port)
    except ValueError as exc:
        raise FlashError(str(exc)) from exc
    if plan.mode not in ("bootrom", "both") and not plan.legacy_fullimage and selected != plan.port:
        raise FlashError("Reprepare the flash plan for a changed endpoint")
    bundle = _verified_plan_bundle(plan)

    instant = time.time() if now is None else now
    fresh = plan.evidence
    product = serial = generation = None
    reconnect_confirmation = False
    capacity = None
    if plan.mode in ("bootrom", "both") or plan.legacy_fullimage:
        if _transport(selected) != "usb":
            raise FlashError("Bootloader start requires a USB serial port")
        age = instant - plan.evidence.observed_at
        if age < 0 or age > EVIDENCE_MAX_AGE:
            raise FlashError("The pre-bootloader hw version probe is stale; reconnect normally and prepare again")
        bootloader = probe_bootloader(selected)
        if bootloader.observed_at <= plan.evidence.observed_at:
            raise FlashError("The USB reconnect check must be newer than the firmware probe")
        reconnect_confirmation = requires_same_device_confirmation(
            plan.evidence.usb_generation, bootloader)
        if bootloader.model_hint == "PM5" and plan.model != "pm5":
            raise FlashError("Bootloader USB product identifies a different device family")
        if bootloader.model_hint == "PM3RDV4" and plan.model != "rdv4":
            raise FlashError("Bootloader USB product identifies a different device family")
        product, serial, generation = bootloader.product, bootloader.serial, bootloader.usb_generation
        if plan.legacy_fullimage:
            if (reconnect_confirmation or not plan.evidence.usb_serial or not serial
                    or not generation or plan.evidence.usb_serial != serial):
                raise FlashError("Legacy RDV4 fullimage requires a proved new USB enumeration with the same serial")
            capacity = probe_bootloader_capacity(bundle.client, selected)
            after = probe_bootloader(selected)
            if (after.port != bootloader.port or after.serial != serial
                    or after.usb_generation != generation):
                raise FlashError("USB identity changed during the read-only bootloader capacity check")
            product, serial, generation = after.product, after.serial, after.usb_generation
    else:
        legacy_bundle = bundle if plan.evidence.probe_kind == "legacy_rdv4_v7" else None
        fresh = (probe_device(bundle.client, selected, legacy_rdv4_bundle=legacy_bundle)
                 if legacy_bundle is not None else probe_device(bundle.client, selected))
        if fresh.model != plan.model:
            raise FlashError("Live device model changed after flash preflight")
        if fresh.probe_kind != plan.evidence.probe_kind:
            raise FlashError("Device firmware protocol changed after flash preflight; prepare a new plan")
        if plan.model == "pm5" and _transport(selected) != "usb" and (
                not plan.evidence.processor_uid
                or fresh.processor_uid != plan.evidence.processor_uid):
            raise FlashError("PM5 Processor Unique ID changed or is missing after wireless flash preflight")
        if plan.mode == "bwm":
            status = probe_bwm_status(bundle.client, selected)
            if status.charge_percent < 50:
                raise FlashError("Charge the PM5 battery to at least 50% before upgrading the BWM")
        product, serial, generation = fresh.usb_product, fresh.usb_serial, fresh.usb_generation

    original = plan.evidence.usb_serial
    usb = _transport(selected) == "usb"
    if usb and original and serial and original != serial:
        raise FlashError("USB serial changed after flash preflight; select the original device")
    needs_confirmation = usb and (not original or not serial or reconnect_confirmation)
    checked_plan = replace(plan, bundle=bundle, port=selected, evidence=fresh,
                           usb_generation=generation, bootloader_capacity=capacity)
    if checked_plan.legacy_fullimage:
        _require_legacy_fullimage_capacity(checked_plan)
    return FlashStartCheck(checked_plan, needs_confirmation, product, serial, generation)


class FlashJob:
    """Two-step state machine; pauses after bootrom for a physical reconnect."""

    def __init__(self, plan: FlashPlan, *, process_factory: Callable[..., ProcessSession] = DetachedFlashSession):
        self.plan = plan
        self.process_factory = process_factory
        self.state = "ready"
        self.step_index = 0
        self.session: ProcessSession | None = None
        self.active_port = plan.port
        self.active_usb_generation = plan.usb_generation
        self.last_step_finished_at: float | None = None
        self.verification: FlashVerification | None = None
        self._recent_output = ""
        self._prompt_answered = False

    @property
    def alive(self) -> bool:
        return self.state == "running" and bool(self.session and self.session.alive)

    def _start_step(self) -> None:
        # Recheck at every write boundary, including the fullimage step after
        # bootrom reconnect. A later PM0 build can share the upstream SHA.
        _verified_plan_bundle(self.plan)
        if self.plan.legacy_fullimage:
            expected = _require_legacy_fullimage_capacity(self.plan)
            before = probe_bootloader(self.active_port)
            if (before.serial != self.plan.evidence.usb_serial
                    or before.usb_generation != self.plan.usb_generation):
                raise FlashError("RDV4 USB identity changed before the fullimage write")
            actual = probe_bootloader_capacity(self.plan.bundle.client, self.active_port)
            if (actual.version != expected.version or actual.chipinfo != expected.chipinfo
                    or actual.flags != expected.flags or actual.flash_kib != 512
                    or actual.chiptype_observed != expected.chiptype_observed):
                raise FlashError("RDV4 bootloader capability changed before the fullimage write")
            after = probe_bootloader(self.active_port)
            if (after.serial != before.serial or after.usb_generation != before.usb_generation):
                raise FlashError("RDV4 USB identity changed before the fullimage write")
        step = self.plan.steps[self.step_index]
        argv = list(step.argv)
        argv[argv.index("--port") + 1] = self.active_port
        self._recent_output = ""
        self._prompt_answered = False
        self.session = self.process_factory(argv, cwd=self.plan.bundle.path)
        if isinstance(self.session, DetachedFlashSession):
            capacity = self.plan.bootloader_capacity if self.plan.legacy_fullimage else None
            self.session.configure_guard(
                source_sha=self.plan.bundle.sha,
                manifest_sha256=hashlib.sha256(
                    (self.plan.bundle.path / MANIFEST).read_bytes()).hexdigest(),
                model=self.plan.model, mode=self.plan.mode,
                probe_kind=self.plan.evidence.probe_kind,
                processor_uid=self.plan.evidence.processor_uid,
                port=self.active_port,
                usb_serial=self.plan.evidence.usb_serial,
                usb_generation=self.active_usb_generation,
                bootloader_mode=(self.plan.mode in ("bootrom", "both")
                                 or self.plan.legacy_fullimage),
                legacy_capacity=({field: getattr(capacity, field) for field in
                                  ("version", "chipinfo", "flags", "flash_kib", "chiptype_observed")}
                                 if capacity is not None else None),
            )
        self.session.start()
        self.state = "running"

    def start(self) -> None:
        if self.state != "ready":
            raise FlashError(f"Cannot start a flash job in state {self.state}")
        self._start_step()

    def continue_after_reconnect(self, *, bootloader: BootloaderEvidence,
                                 confirmed_same_device: bool = False) -> None:
        if self.state != "awaiting_reconnect":
            raise FlashError("No flash step is waiting for a reconnect")
        try:
            new_port = validate_endpoint(bootloader.port)
        except ValueError as exc:
            raise FlashError(str(exc)) from exc
        if _transport(new_port) != "usb":
            raise FlashError("Bootloader reconnection requires USB")
        if not re.search(r"proxmark|\bpm[35]\b|rdv4", bootloader.product, re.I):
            raise FlashError("Bootloader USB product identity could not be verified")
        if (bootloader.observed_at <= self.plan.evidence.observed_at
                or time.time() - bootloader.observed_at > EVIDENCE_MAX_AGE):
            raise FlashError("A fresh USB reconnect check is required after the prior flash step")
        if self.last_step_finished_at is None or bootloader.observed_at <= self.last_step_finished_at:
            raise FlashError("The USB reconnect check must follow the completed flash step")
        reconnect_confirmation = requires_same_device_confirmation(
            self.active_usb_generation, bootloader)
        if (self.plan.evidence.usb_serial and bootloader.serial
                and self.plan.evidence.usb_serial != bootloader.serial):
            raise FlashError("The reconnected USB serial differs from the selected device")
        if (not self.plan.evidence.usb_serial or not bootloader.serial or reconnect_confirmation) and not confirmed_same_device:
            raise FlashError("Confirm this is the same physical device and that it was reconnected before continuing")
        if bootloader.model_hint == "PM5" and self.plan.model != "pm5":
            raise FlashError("Bootloader USB product identifies a different device family")
        if bootloader.model_hint == "PM3RDV4" and self.plan.model != "rdv4":
            raise FlashError("Bootloader USB product identifies a different device family")
        _preflight_port(new_port)
        self.active_port = new_port
        self.active_usb_generation = bootloader.usb_generation
        self._start_step()

    def poll(self) -> list[FlashEvent]:
        if self.state != "running" or self.session is None:
            return []
        step = self.plan.steps[self.step_index]
        events: list[FlashEvent] = []
        for item in self.session.poll():
            if item.kind == "output":
                self._recent_output = (self._recent_output + item.text)[-4096:]
                events.append(FlashEvent("output", item.text, step.label))
            elif item.kind == "exit":
                self.session.close()
                if item.returncode == 0:
                    self.last_step_finished_at = time.time()
                    self.step_index += 1
                    if self.step_index < len(self.plan.steps):
                        self.state = "awaiting_reconnect"
                        if self.plan.model == "pm5" and self.plan.first_flash:
                            message = "Unplug; keep the BWM and battery removed. Reconnect in bootloader mode for fullimage."
                            if self.plan.bundle.manifest["profiles"]["pm5"].get("bwm"):
                                message += " Upgrade the BWM separately after charging above 50%."
                            else:
                                message += " This bundle has no BWM image; use a master bundle for a later guided BWM upgrade."
                        else:
                            message = "Reconnect in bootloader mode before the next step."
                        events.append(FlashEvent("awaiting_reconnect", message, step.label, 0))
                    else:
                        self.state = "awaiting_verification"
                        events.append(FlashEvent("awaiting_verification", "Flash command finished. Reconnect and verify hw version and hw status.", step.label, 0))
                elif (self.plan.mode == "bwm" and
                      _BWM_UNKNOWN_RESULT in _ANSI.sub("", self._recent_output)):
                    # Upstream may have finalized the ESP image before its final
                    # reply was lost. Check the live version before any retry.
                    self.last_step_finished_at = time.time()
                    self.step_index += 1
                    self.state = "awaiting_verification"
                    events.append(FlashEvent(
                        "awaiting_verification_unknown",
                        "BWM upload ended without final confirmation. Reconnect the PM5 and check hw status before retrying.",
                        step.label, item.returncode))
                else:
                    self.state = "failed"
                    events.append(FlashEvent("failure", "Upstream flash command failed; inspect the output and recover over USB.", step.label,
                                             item.returncode))
        return events

    def verify_after_reconnect(self, port: str, *, confirmed_same_device: bool = False,
                               runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
                               timeout: float = 20.0) -> FlashVerification:
        """Confirm live model, status and pinned firmware revision after flashing."""
        if self.state != "awaiting_verification":
            raise FlashError("The flash command has not finished successfully")
        port = validate_endpoint(port)
        # A wireless endpoint has no USB serial to bind a post-flash response
        # to the target.  A different BLE address or network endpoint could be
        # another PM5 running the same image, so do not report it as verified.
        # USB reconnects may move tty nodes; their serial is checked below.
        if port != self.plan.port and (
                _transport(port) != "usb" or _transport(self.plan.port) != "usb"):
            raise FlashError("Verify a wireless flash through the same endpoint used for the write")
        device = probe_device(self.plan.bundle.client, port, timeout=timeout, runner=runner)
        if device.model != self.plan.model:
            raise FlashError("Reconnected device model does not match the flashed profile")
        if self.plan.model == "pm5" and _transport(self.plan.port) != "usb" and (
                not self.plan.evidence.processor_uid
                or device.processor_uid != self.plan.evidence.processor_uid):
            raise FlashError("PM5 Processor Unique ID changed or is missing after wireless flash")
        if _transport(port) == "usb":
            original = self.plan.evidence.usb_serial
            if original and device.usb_serial and original != device.usb_serial:
                raise FlashError("Reconnected USB serial differs from the flashed device")
            if (not original or not device.usb_serial) and not confirmed_same_device:
                raise FlashError("Confirm this is the same physical device before accepting the flash")
        try:
            result = runner([str(self.plan.bundle.client), "--port", port, "--command", "hw status"],
                            cwd=self.plan.bundle.path, capture_output=True, text=True,
                            timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise FlashError(f"Post-flash hw status failed: {exc}") from exc
        if result.returncode != 0 or not (result.stdout + result.stderr).strip():
            raise FlashError("Post-flash hw status did not complete")
        status_output = _ANSI.sub("", result.stdout + "\n" + result.stderr)
        mode = self.plan.mode
        bootrom_match = (_component_revision_match(device.version_output, self.plan.bundle,
                                                    self.plan.model, "Bootrom")
                         if mode in ("bootrom", "both") else None)
        os_match = (_component_revision_match(device.version_output, self.plan.bundle,
                                              self.plan.model, "OS")
                    if mode in ("fullimage", "both") else None)
        pm5_profile = self.plan.bundle.manifest["profiles"]["pm5"]
        files = self.plan.bundle.manifest["files"]
        # An upstream (ok) FPGA status is only a comparison to PM0's selected
        # revision when that revision includes the exact FPGA resource. Older
        # manifests did not declare it in the profile, so use their inventory.
        fpga_resource = pm5_profile.get(
            "fpga", "client/resources/fpga_pm5.bin" if "client/resources/fpga_pm5.bin" in files else None)
        fpga_match = (_pm5_fpga_match(device.version_output)
                      if self.plan.model == "pm5" and mode in ("fullimage", "both")
                      and fpga_resource and fpga_resource in files else None)
        bwm_resource = pm5_profile.get("bwm")
        bwm_match = (_bwm_revision_match(self.plan.bundle.path / bwm_resource, status_output)
                     if self.plan.model == "pm5" and mode in ("fullimage", "both", "bwm")
                     and bwm_resource and bwm_resource in files else None)
        revision_match = bwm_match if mode == "bwm" else _revision_match(
            device.version_output, self.plan.bundle, self.plan.model, mode)
        complete = revision_match is True
        if self.plan.model == "pm5" and mode in ("fullimage", "both"):
            complete = complete and fpga_match is True and bwm_match is True
        bwm_deferred = self.plan.model == "pm5" and mode in ("fullimage", "both")
        self.verification = FlashVerification(device.model, port, device.version_output,
                                              status_output, revision_match, bootrom_match, os_match,
                                              fpga_match, bwm_match, bwm_deferred, complete)
        self.state = "verified" if complete else "verification_incomplete"
        return self.verification

    @property
    def awaiting_prompt(self) -> bool:
        return (self.state == "running" and not self._prompt_answered
                and _FLASH_CONTINUE_PROMPT in _ANSI.sub("", self._recent_output))

    def send(self, text: str) -> None:
        if self.session is None or text != "\n" or not self.awaiting_prompt:
            raise FlashError("Wait for the upstream flash confirmation prompt before continuing")
        self.session.send(text)
        self._prompt_answered = True

    def interrupt(self) -> None:
        if self.state == "running" and self.session is not None:
            self.session.interrupt()
        self.state = "cancelled"

    def close(self) -> None:
        if self.session is not None:
            self.session.close()


def run_flash(plan: FlashPlan, *, process_factory: Callable[..., ProcessSession] = DetachedFlashSession) -> FlashJob:
    """Return an unstarted job. The caller starts it after showing preflight."""
    if not isinstance(plan, FlashPlan):
        raise FlashError("A prepared flash plan is required")
    return FlashJob(plan, process_factory=process_factory)
