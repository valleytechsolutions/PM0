"""Pinned Proxmark3 bundles, verification, activation, and rollback.

The normal path installs a PM0 ARM64 bundle built from an exact upstream SHA.
The updater never writes to an attached Proxmark; firmware flashing is a
separate, explicitly selected operation in :mod:`pm0.flash`.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from . import releases


MANIFEST = "pm0-manifest.json"
CATALOG = "pm0-catalog.json"
BWM_IMAGE = "client/resources/proxmark5_ble_wifi_module.bin"
BWM_SHA512 = "client/resources/proxmark5_ble_wifi_module.sha512.txt"
PM5_FPGA_IMAGE = "client/resources/fpga_pm5.bin"
PM5_RECOVERY_IMAGE = "pm0-firmware/pm5/recovery.bin"
LEGACY_RDV4_PROBE = "pm0-legacy/rdv4-v7/proxmark3"
LEGACY_RDV4_SOURCE_SHA = "aaacc75e9fc4eb8d0bca4d834423a57f9b90f36f"
GRAPH_BRIDGE = "client/src/guidummy.cpp"
TUNE_STREAM_SOURCE = "client/src/ui.c"
BOOTLOADER_PROBE_SOURCE = "client/src/proxmark3.c"
RECOVERY_SCRIPT = "client/pyscripts/mfulc_counterfeit_recovery.py"
BATTERY_GRAPH_SCRIPT = "client/pyscripts/pm5_battery_test_graph.py"
SCRIPT_GRAPHICS_HELPER = "client/pyscripts/_pm0_graphics.py"
THEREMIN_SCRIPT = "client/pyscripts/theremin.py"
PYAMIIBO_SOURCE_SHA256 = "63b0c26dd4a6805b3e8655797be93f195d13fe611548eb21111fec4890345542"
PYAMIIBO_ARCHIVE = "third_party/pyamiibo-0.2.tar.gz"
VENDOR_AMIIBO_HASHES = {
    "client/pyscripts/amiibo/__init__.py": "0c713200698a4bc366b5723e9088fe5ff4b7a8367cfdcb61aae3fc6bc5b54eec",
    "client/pyscripts/amiibo/cli.py": "ebde401de5c785e8e0742d305bb38262c030be1135cd2a4aa4d74dc574f603cb",
    "client/pyscripts/amiibo/crypto.py": "906770621b46183ca80034950a984ec6f5b1f50a07e39c59717a886ee797820a",
    "client/pyscripts/amiibo/keys.py": "4e0f7f773b1fd544e9774248d2f183792573847613f80861cdd027b48f15cda4",
    "client/pyscripts/amiibo/ntag.py": "6e35acde72b317a7800fc2308e28c8f5a4c2da9dcc7bdf9eea2a78a81785c35d",
    "client/pyscripts/amiibo/LICENSE.txt": "589ed823e9a84c56feb95ac58e7cf384626b9cbf4fda2a907bc36e103de1bad2",
}
CPU_TOOL_BINARIES = (
    "tools/mfc/card_only/staticnested_1nt",
    "tools/mfc/card_only/staticnested_2x1nt_rf08s",
    "tools/mfc/card_only/staticnested_2x1nt_rf08s_1key",
    "tools/mfulc_des_brute/mfulc_des_brute",
)
GENERATED_LUA_MODULES = (
    ("client/lualibs/pm3_cmd.lua", "client/pm3_cmd_h2lua.awk", "include/pm3_cmd.h"),
    ("client/lualibs/mfc_default_keys.lua", "client/default_keys_dic2lua.awk",
     "client/dictionaries/mfc_default_keys.dic"),
)
SOURCE_REPO = releases.SOURCE_REPO
BUILDS_API = "https://api.github.com/repos/valleytechsolutions/PM0/releases/tags"
SYSTEM_BUNDLES = Path("/usr/share/APPLaunch/apps/pm0/upstream")
PROFILES = {
    "pm3generic": ("PM3GENERIC", ""),
    "rdv4": ("PM3RDV4", "BTADDON"),
    "pm5": ("PM5", "BWM"),
}
MAX_BUNDLE_BYTES = 1024 * 1024 * 1024
MAX_FILES = 50000
MAX_SIDECAR_BYTES = 256
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_SHA256_SIDECAR = re.compile(r"([0-9a-fA-F]{64}) [ *]([^\r\n]+)")


class BundleError(RuntimeError):
    """A bundle is unavailable, incomplete, or failed verification."""


@dataclass(frozen=True)
class BundleInfo:
    sha: str
    channel: str
    ref: str
    path: Path
    manifest: dict[str, Any]
    system: bool = False

    @property
    def client(self) -> Path:
        return self.path / "client" / "proxmark3"

    @property
    def legacy_rdv4_probe(self) -> Path | None:
        record = self.manifest.get("legacy_rdv4_probe")
        return self.path / LEGACY_RDV4_PROBE if record is not None else None


def data_root() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "pm0" / "client"


def check(channel: str = "master") -> releases.SourceRef:
    return releases.resolve(channel)


def _valid_sha(value: Any) -> str:
    if not isinstance(value, str) or not _SHA.fullmatch(value.lower()):
        raise BundleError("Bundle has no valid 40-character upstream SHA")
    return value.lower()


def _valid_digest(value: Any) -> str:
    if not isinstance(value, str) or not _DIGEST.fullmatch(value.lower()):
        raise BundleError("Bundle file has no valid SHA-256 digest")
    return value.lower()


def _safe_name(name: str) -> str:
    path = PurePosixPath(name)
    if (not name or name.startswith("/") or "\\" in name or path.is_absolute()
            or str(path) != name
            or any(part in ("", ".", "..") for part in path.parts)):
        raise BundleError(f"Unsafe bundle path: {name!r}")
    return str(path)


def load_manifest(root: Path, *, verify_files: bool = False, expected_sha: str | None = None) -> BundleInfo:
    """Check source identity, required components, and optionally every file hash."""
    try:
        data = json.loads((root / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BundleError(f"Missing or invalid {MANIFEST}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise BundleError("Unsupported PM0 bundle manifest schema")
    source = data.get("source")
    if not isinstance(source, dict) or source.get("repository") != SOURCE_REPO:
        raise BundleError("Bundle does not identify the RfidResearchGroup source repository")
    sha = _valid_sha(source.get("sha"))
    if expected_sha is not None and sha != _valid_sha(expected_sha):
        raise BundleError("Bundle source SHA does not match the selected upstream revision")
    files = data.get("files")
    if not isinstance(files, dict) or not files:
        raise BundleError("Bundle has no file hash inventory")
    required = {"client/proxmark3", CATALOG, GRAPH_BRIDGE}
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or set(profiles) != set(PROFILES):
        raise BundleError("Bundle is missing a required firmware profile")
    for profile, (platform, extras) in PROFILES.items():
        entry = profiles[profile]
        if not isinstance(entry, dict) or entry.get("platform") != platform or entry.get("extras") != extras:
            raise BundleError(f"Firmware build flags do not match {profile}")
        for component in ("bootrom", "fullimage"):
            rel = f"pm0-firmware/{profile}/{component}.elf"
            if entry.get(component) != rel:
                raise BundleError(f"Firmware path does not match {profile}/{component}")
            required.add(rel)
    pm5 = profiles["pm5"]
    bwm_available = pm5.get("bwm") == BWM_IMAGE and pm5.get("bwm_sha512") == BWM_SHA512
    if bwm_available:
        required.update((BWM_IMAGE, BWM_SHA512))
    elif (source.get("channel") != "stable" or pm5.get("bwm") is not None
          or pm5.get("bwm_sha512") is not None
          or BWM_IMAGE in files or BWM_SHA512 in files):
        raise BundleError("PM5 profile is missing its BWM image or SHA-512 sidecar")
    # Bundles before this capability field used the required file inventory.
    fpga_path = pm5.get("fpga", PM5_FPGA_IMAGE if PM5_FPGA_IMAGE in files else None)
    fpga_available = fpga_path == PM5_FPGA_IMAGE
    if fpga_available:
        required.add(PM5_FPGA_IMAGE)
    elif (source.get("channel") != "stable" or fpga_path is not None
          or PM5_FPGA_IMAGE in files):
        raise BundleError("PM5 profile is missing its FPGA comparison resource")
    recovery_path = pm5.get("recovery")
    recovery_available = recovery_path == PM5_RECOVERY_IMAGE
    if recovery_available:
        required.add(PM5_RECOVERY_IMAGE)
    elif recovery_path is not None or PM5_RECOVERY_IMAGE in files:
        raise BundleError("PM5 profile has an invalid recovery image path")
    tool_binaries = data.get("tool_binaries")
    if tool_binaries is not None:
        if tool_binaries != list(CPU_TOOL_BINARIES):
            raise BundleError("Bundle CPU tool inventory differs from the PM0 build")
        required.update(tool_binaries)
    legacy_probe = data.get("legacy_rdv4_probe")
    if legacy_probe is not None:
        if (not isinstance(legacy_probe, dict)
                or legacy_probe.get("path") != LEGACY_RDV4_PROBE
                or legacy_probe.get("repository") != SOURCE_REPO
                or legacy_probe.get("source_sha") != LEGACY_RDV4_SOURCE_SHA
                or legacy_probe.get("capabilities_version") != 7):
            raise BundleError("RDV4 legacy probe provenance differs from the pinned RRG release")
        required.add(LEGACY_RDV4_PROBE)
    vendored = data.get("vendored", {})
    if not isinstance(vendored, dict):
        raise BundleError("Bundle vendored source inventory is invalid")
    vendor = vendored.get("pyamiibo")
    if vendor is not None:
        if not isinstance(vendor, dict) or vendor.get("version") != "0.2" or \
                vendor.get("archive") != PYAMIIBO_ARCHIVE or \
                vendor.get("source_sha256") != PYAMIIBO_SOURCE_SHA256 or \
                files.get(PYAMIIBO_ARCHIVE) != PYAMIIBO_SOURCE_SHA256 or \
                any(files.get(name) != digest for name, digest in VENDOR_AMIIBO_HASHES.items()):
            raise BundleError("Bundle PyAmiibo source differs from the reviewed version")
        required.update(VENDOR_AMIIBO_HASHES)
        required.add(PYAMIIBO_ARCHIVE)
    if not required.issubset(files):
        raise BundleError("Bundle is missing required client, catalog, firmware, or tool files")
    for name, digest in files.items():
        _safe_name(name)
        _valid_digest(digest)
    generated_lua = data.get("generated_lua")
    if generated_lua is not None:
        expected = {target: (generator, input_name)
                    for target, generator, input_name in GENERATED_LUA_MODULES}
        if not isinstance(generated_lua, dict) or set(generated_lua) != set(expected):
            raise BundleError("Bundle generated Lua module inventory is incomplete")
        for target, (generator, input_name) in expected.items():
            record = generated_lua[target]
            if (not isinstance(record, dict)
                    or record.get("generator") != generator
                    or record.get("input") != input_name
                    or record.get("sha256") != files.get(target)
                    or record.get("generator_sha256") != files.get(generator)
                    or record.get("input_sha256") != files.get(input_name)):
                raise BundleError(f"Bundle generated Lua provenance disagrees with file hashes: {target}")
    features = data.get("features")
    if not isinstance(features, dict) or not all(features.get(key) is True for key in
                                                 ("bluetooth", "python_scripts", "graphics_bridge")):
        raise BundleError("Bundle lacks required client features")
    for key, available in (("pm5_bwm_firmware", bwm_available),
                           ("pm5_fpga_resource", fpga_available),
                           ("pm5_recovery_image", recovery_available)):
        if key in features and features[key] is not available:
            raise BundleError(f"Bundle {key} capability disagrees with its PM5 profile")
    no_bwm_flag = features.get("pm5_no_bwm_flash_flag")
    if no_bwm_flag is not None and (not isinstance(no_bwm_flag, bool)
                                 or (no_bwm_flag is False and source.get("channel") != "stable")):
        raise BundleError("Bundle PM5 flasher flag capability is invalid")
    if no_bwm_flag is not None and "client/src/proxmark3.c" not in files:
        raise BundleError("Bundle PM5 flasher flag has no pinned client source")
    adaptations = data.get("adaptations")
    if not isinstance(adaptations, dict):
        raise BundleError("Bundle adaptation inventory is invalid")
    adaptation = adaptations.get("graphics_bridge")
    if not isinstance(adaptation, dict) or adaptation.get("path") != GRAPH_BRIDGE or \
            adaptation.get("sha256") != files.get(GRAPH_BRIDGE):
        raise BundleError("Bundle does not identify the PM0 graphics bridge patch")
    script_adaptation = adaptations.get("cuda_tool_lookup")
    if script_adaptation is not None and (
            not isinstance(script_adaptation, dict)
            or script_adaptation.get("path") != RECOVERY_SCRIPT
            or RECOVERY_SCRIPT not in files
            or script_adaptation.get("sha256") != files.get(RECOVERY_SCRIPT)):
        raise BundleError("Bundle does not identify the PM0 optional CUDA lookup patch")
    graph_script = adaptations.get("battery_graph_display")
    graph_helper = adaptations.get("script_graphics_helper")
    if (graph_script is None) != (graph_helper is None):
        raise BundleError("Bundle is missing a PM0 battery graph display component")
    for record, path in ((graph_script, BATTERY_GRAPH_SCRIPT),
                         (graph_helper, SCRIPT_GRAPHICS_HELPER)):
        if record is not None and (not isinstance(record, dict)
                                   or record.get("path") != path
                                   or path not in files
                                   or record.get("sha256") != files.get(path)):
            raise BundleError("Bundle does not identify its PM0 battery graph display adaptation")
    tune_source = adaptations.get("tune_value_stream")
    theremin_script = adaptations.get("theremin_embedded_client")
    if (tune_source is None) != (theremin_script is None):
        raise BundleError("Bundle is missing a PM0 theremin stream component")
    for record, path in ((tune_source, TUNE_STREAM_SOURCE),
                         (theremin_script, THEREMIN_SCRIPT)):
        if record is not None and (not isinstance(record, dict)
                                   or record.get("path") != path
                                   or path not in files
                                   or record.get("sha256") != files.get(path)):
            raise BundleError("Bundle does not identify its PM0 theremin stream adaptation")
    if "theremin_stream" in features and features["theremin_stream"] is not (tune_source is not None):
        raise BundleError("Bundle theremin stream feature disagrees with its checked adaptations")
    bootloader_probe = adaptations.get("rdv4_bootloader_probe")
    probe_flag = features.get("rdv4_bootloader_probe")
    if probe_flag is not None and not isinstance(probe_flag, bool):
        raise BundleError("Bundle RDV4 bootloader probe capability is invalid")
    if (probe_flag is True) is not (bootloader_probe is not None):
        raise BundleError("Bundle RDV4 bootloader probe feature disagrees with its checked adaptation")
    if bootloader_probe is not None:
        if (not isinstance(bootloader_probe, dict)
                or bootloader_probe.get("path") != BOOTLOADER_PROBE_SOURCE
                or bootloader_probe.get("sha256") != files.get(BOOTLOADER_PROBE_SOURCE)
                or bootloader_probe.get("source") != "PM0 patches/apply_bootloader_probe.py"):
            raise BundleError("Bundle does not identify the checked RDV4 bootloader probe")
        probe_source = root / BOOTLOADER_PROBE_SOURCE
        if (not probe_source.is_file() or _hash_file(probe_source) != files[BOOTLOADER_PROBE_SOURCE]
                or "PM0_BOOTLOADER_PROBE" not in probe_source.read_text(encoding="utf-8")):
            raise BundleError("Bundle RDV4 bootloader probe source differs from its adaptation")
    build = data.get("build")
    if not isinstance(build, dict) or build.get("architecture") != "arm64" or build.get("baseline") != "debian-trixie":
        raise BundleError("Bundle does not identify the Cardputer Zero ARM64 build baseline")
    if verify_files:
        actual = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
        if actual != set(files) | {MANIFEST}:
            missing = (set(files) | {MANIFEST}) - actual
            extra = actual - (set(files) | {MANIFEST})
            raise BundleError(f"Bundle file inventory differs (missing={len(missing)}, extra={len(extra)})")
        for name, digest in files.items():
            if _hash_file(root / name) != digest:
                raise BundleError(f"SHA-256 mismatch: {name}")
        if no_bwm_flag is not None:
            has_flag = "--no-bwm" in (root / "client/src/proxmark3.c").read_text(encoding="utf-8")
            if has_flag is not no_bwm_flag:
                raise BundleError("Bundle PM5 flasher flag capability disagrees with its pinned client source")
        if bwm_available:
            _verify_bwm_sidecar(root)
    return BundleInfo(sha, source.get("channel", "unknown"), source.get("ref", sha), root, data)


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _read_sha256_sidecar(path: Path, archive_name: str) -> str:
    """Bind a bounded sha256sum sidecar to the exact archive it accompanies."""
    with Path(path).open("rb") as stream:
        raw = stream.read(MAX_SIDECAR_BYTES + 1)
    if len(raw) > MAX_SIDECAR_BYTES:
        raise BundleError("PM0 bundle SHA-256 sidecar is too large")
    try:
        lines = raw.decode("ascii").splitlines()
    except UnicodeError as exc:
        raise BundleError("PM0 bundle SHA-256 sidecar is not ASCII") from exc
    match = _SHA256_SIDECAR.fullmatch(lines[0]) if len(lines) == 1 else None
    if match is None or match.group(2) != archive_name:
        raise BundleError("PM0 bundle SHA-256 sidecar must name the selected archive")
    return _valid_digest(match.group(1))


def _verify_bwm_sidecar(root: Path) -> None:
    try:
        body = (root / BWM_SHA512).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError) as exc:
        raise BundleError(f"BWM SHA-512 sidecar cannot be read: {exc}") from exc
    match = re.fullmatch(r"([0-9a-fA-F]{128})\s+\*?proxmark5_ble_wifi_module\.bin", body)
    if not match:
        raise BundleError("BWM SHA-512 sidecar has an invalid format")
    h = hashlib.sha512()
    with (root / BWM_IMAGE).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(block)
    if h.hexdigest() != match.group(1).lower():
        raise BundleError("BWM image does not match its SHA-512 sidecar")


def extract_bundle(archive: Path, destination: Path, expected_sha: str | None = None) -> BundleInfo:
    """Safely extract and verify a local bundle to a new destination directory."""
    archive, destination = Path(archive), Path(destination)
    if destination.exists():
        raise BundleError(f"Bundle destination already exists: {destination}")
    destination.mkdir(parents=True)
    total = 0
    count = 0
    try:
        with tarfile.open(archive, "r:gz") as tar:
            for member in tar:
                name = _safe_name(member.name)
                count += 1
                if count > MAX_FILES:
                    raise BundleError("Bundle has too many files")
                target = destination.joinpath(*PurePosixPath(name).parts)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    raise BundleError(f"Bundle contains a link or special file: {name}")
                total += member.size
                if total > MAX_BUNDLE_BYTES:
                    raise BundleError("Bundle exceeds the size limit")
                target.parent.mkdir(parents=True, exist_ok=True)
                stream = tar.extractfile(member)
                if stream is None:
                    raise BundleError(f"Cannot read {name} from bundle")
                with stream, target.open("wb") as output:
                    shutil.copyfileobj(stream, output, 1024 * 1024)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
        info = load_manifest(destination, verify_files=True, expected_sha=expected_sha)
        if not os.access(info.client, os.X_OK):
            raise BundleError("Bundled Proxmark client is not executable")
        for name in info.manifest.get("tool_binaries", ()):
            if not os.access(destination / name, os.X_OK):
                raise BundleError(f"Bundled recovery tool is not executable: {name}")
        if info.legacy_rdv4_probe is not None and not os.access(info.legacy_rdv4_probe, os.X_OK):
            raise BundleError("Bundled RDV4 v7 read-only probe client is not executable")
        return info
    except Exception:
        if destination.is_dir():
            shutil.rmtree(destination)
        raise


@contextmanager
def _lock(root: Path):
    if os.name != "posix":
        raise BundleError("PM0 installation requires the Cardputer Zero or another Linux system")
    import fcntl

    root.mkdir(parents=True, exist_ok=True)
    with (root / ".update.lock").open("w") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield


def _user_link(root: Path, name: str) -> Path | None:
    link = root / name
    if not link.is_symlink():
        return None
    target = link.resolve()
    versions = (root / "versions").resolve()
    if target.parent != versions or not target.is_dir():
        raise BundleError(f"{link} points outside the PM0 versions directory")
    return target


def _set_link(root: Path, name: str, target: Path) -> None:
    temporary = root / f".{name}-{uuid4().hex}"
    temporary.symlink_to(Path("versions") / target.name, target_is_directory=True)
    temporary.replace(root / name)


def _candidate_path(versions: Path, sha: str) -> Path:
    """Resolve the latest candidate without changing any installed build."""
    alias = versions / f".latest-{sha}"
    if not alias.is_symlink():
        target = versions / sha
        if target.is_symlink():
            raise BundleError(f"{target} must be a PM0 build directory")
        return target
    target = alias.resolve()
    if (target.parent != versions.resolve() or not target.is_dir()
            or not (target.name == sha or target.name.startswith(sha + "-"))):
        raise BundleError(f"{alias} points outside the PM0 builds for {sha[:12]}")
    return target


def _set_candidate(versions: Path, sha: str, target: Path) -> None:
    alias = versions / f".latest-{sha}"
    temporary = versions / f".latest-{sha}-{uuid4().hex}"
    try:
        temporary.symlink_to(target.name, target_is_directory=True)
        temporary.replace(alias)
    finally:
        temporary.unlink(missing_ok=True)


def active_bundle(root: Path | None = None) -> BundleInfo | None:
    root = Path(root) if root is not None else data_root()
    user = _user_link(root, "current")
    if user:
        return load_manifest(user)
    system = SYSTEM_BUNDLES / "current"
    if system.is_dir():
        info = load_manifest(system)
        return BundleInfo(info.sha, info.channel, info.ref, system, info.manifest, system=True)
    return None


def status(root: Path | None = None) -> str:
    root = Path(root) if root is not None else data_root()
    current = active_bundle(root)
    previous = _user_link(root, "previous")
    current_label = f"{current.sha[:12]} ({'system' if current.system else current.channel})" if current else "not installed"
    staged = [sha[:12] for sha, _ in staged_candidates(root)]
    return (f"Current: {current_label}\nPrevious: {previous.name[:12] if previous else 'none'}"
            f"\nStaged: {', '.join(staged) if staged else 'none'}")


def staged_candidates(root: Path | None = None) -> list[tuple[str, Path]]:
    """Return newest unselected candidates, resolving same-SHA build aliases."""
    root = Path(root) if root is not None else data_root()
    versions = root / "versions"
    if not versions.is_dir():
        return []
    current = active_bundle(root)
    previous = _user_link(root, "previous")
    candidates: list[tuple[str, Path]] = []
    for path in versions.iterdir():
        if not path.is_dir() or path.is_symlink() or not _SHA.fullmatch(path.name):
            continue
        target = _candidate_path(versions, path.name)
        if not target.is_dir():
            continue
        if ((current is not None and target.resolve() == current.path.resolve())
                or (previous is not None and target.resolve() == previous.resolve())):
            continue
        candidates.append((path.name, target))
    return sorted(candidates, key=lambda item: (item[1].stat().st_mtime, item[0]), reverse=True)


def stage_bundle(archive: Path, root: Path | None = None, *, expected_sha: str | None = None) -> BundleInfo:
    """Verify and store a bundle without changing the running client."""
    root = Path(root) if root is not None else data_root()
    with _lock(root):
        versions = root / "versions"
        versions.mkdir(exist_ok=True)
        stage = versions / f".staging-{uuid4().hex}"
        try:
            info = extract_bundle(archive, stage, expected_sha=expected_sha)
            target = _candidate_path(versions, info.sha)
            if target.is_dir():
                existing = load_manifest(target, verify_files=True, expected_sha=info.sha)
                digest = _hash_file(stage / MANIFEST)
                if digest == _hash_file(target / MANIFEST):
                    return existing
                # Each verified PM0 build is immutable. A new adaptation for
                # the same upstream SHA gets a new directory; only the small
                # candidate alias changes. Existing flash plans, selections,
                # and rollback links keep their original bytes.
                target = versions / f"{info.sha}-{digest}"
                if target.is_symlink():
                    raise BundleError("A PM0 build identity must be a directory")
                if target.is_dir():
                    retained = load_manifest(target, verify_files=True, expected_sha=info.sha)
                    if _hash_file(target / MANIFEST) != digest:
                        raise BundleError("Stored PM0 build identity disagrees with its manifest")
                else:
                    stage.replace(target)
                    retained = load_manifest(target)
                _set_candidate(versions, info.sha, target)
                return retained
            else:
                target = versions / info.sha
                stage.replace(target)
            return load_manifest(target)
        finally:
            if stage.exists():
                shutil.rmtree(stage)


def install_bundle(archive: Path, root: Path | None = None, *, expected_sha: str | None = None) -> BundleInfo:
    """Backwards compatible name for staging; activation is a separate action."""
    return stage_bundle(archive, root, expected_sha=expected_sha)


def activate_bundle(sha: str, root: Path | None = None, *, port: str | None = None,
                    explicit: bool = False) -> BundleInfo:
    """Activate a staged client after a live handshake or explicit offline choice.

    A failed candidate handshake leaves the current symlink untouched. An
    offline activation requires an explicit user action, never an update check.
    """
    root = Path(root) if root is not None else data_root()
    sha = _valid_sha(sha)
    if port is None and not explicit:
        raise BundleError("Activation requires a live device port or an explicit offline selection")
    with _lock(root):
        target = _candidate_path(root / "versions", sha)
        if not target.is_dir():
            raise BundleError(f"No staged PM0 bundle exists for {sha[:12]}")
        info = load_manifest(target, verify_files=True, expected_sha=sha)
        if port is not None:
            from .flash import FlashError, probe_device

            try:
                if info.legacy_rdv4_probe is not None:
                    probe_device(info.client, port, legacy_rdv4_bundle=info)
                else:
                    probe_device(info.client, port)
            except FlashError as exc:
                raise BundleError(f"Candidate client could not complete a live hw version handshake: {exc}") from exc
        current = _user_link(root, "current")
        if current and current != target:
            _set_link(root, "previous", current)
        _set_link(root, "current", target)
        return info


def rollback(root: Path | None = None) -> str:
    root = Path(root) if root is not None else data_root()
    with _lock(root):
        previous = _user_link(root, "previous")
        current = _user_link(root, "current")
        if previous:
            previous_info = load_manifest(previous, verify_files=True)
            _set_link(root, "current", previous)
            if current:
                _set_link(root, "previous", current)
            return previous_info.sha
        system = SYSTEM_BUNDLES / "current"
        if current and system.is_dir():
            # Validate the fallback before discarding the user's working
            # selection, just as we do for a previous user-installed bundle.
            system_info = load_manifest(system, verify_files=True)
            (root / "current").unlink()
            return system_info.sha
        raise BundleError("No previous PM0 client is available")


def _api_json(url: str) -> Any:
    request = Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "PM0-Updater"})
    with urlopen(request, timeout=20) as response:
        return json.load(response)


def _download(url: str, destination: Path, *, max_bytes: int) -> None:
    request = Request(url, headers={"User-Agent": "PM0-Updater"})
    size = 0
    with urlopen(request, timeout=60) as response, destination.open("wb") as output:
        while block := response.read(1024 * 1024):
            size += len(block)
            if size > max_bytes:
                raise BundleError("Download exceeds the PM0 bundle size limit")
            output.write(block)


def _remote_bundle(ref: releases.SourceRef, root: Path) -> Path:
    tag = f"upstream-{ref.sha}"
    try:
        release = _api_json(f"{BUILDS_API}/{tag}")
    except HTTPError as exc:
        if exc.code == 404:
            raise BundleError(f"No verified PM0 ARM64 bundle is published for {ref.sha[:12]}. "
                              "Import a locally verified bundle until a release is available.") from exc
        raise
    assets = {item.get("name"): item.get("browser_download_url")
              for item in release.get("assets", []) if isinstance(item, dict)}
    name = f"pm0-bundle-{ref.sha}-arm64.tar.gz"
    archive_url, digest_url = assets.get(name), assets.get(name + ".sha256")
    if not archive_url or not digest_url:
        raise BundleError("Published PM0 bundle lacks its archive or SHA-256 sidecar")
    downloads = root / "downloads"
    downloads.mkdir(parents=True, exist_ok=True)
    digest_file = downloads / (name + ".sha256")
    archive = downloads / name
    _download(digest_url, digest_file, max_bytes=MAX_SIDECAR_BYTES)
    digest = _read_sha256_sidecar(digest_file, name)
    temp = downloads / f".{name}.{uuid4().hex}"
    try:
        _download(archive_url, temp, max_bytes=MAX_BUNDLE_BYTES)
        if _hash_file(temp) != digest:
            raise BundleError("Published PM0 bundle SHA-256 does not match its sidecar")
        temp.replace(archive)
    finally:
        temp.unlink(missing_ok=True)
    return archive


def update(root: Path | None = None, channel: str = "master", bundle_path: Path | None = None) -> str:
    """Stage a pinned bundle; select master unless the user chose a channel.

    Local bundles support development and offline installation. Online updates require
    a public, verified PM0 CI release for the resolved upstream commit.
    """
    root = Path(root) if root is not None else data_root()
    if bundle_path is not None:
        archive = Path(bundle_path)
        sidecar = Path(str(archive) + ".sha256")
        if not sidecar.is_file():
            raise BundleError(f"Local bundle is missing its SHA-256 sidecar: {sidecar}")
        digest = _read_sha256_sidecar(sidecar, archive.name)
        if _hash_file(archive) != digest:
            raise BundleError("Local PM0 bundle SHA-256 mismatch")
        return stage_bundle(archive, root).sha
    ref = check(channel)
    archive = _remote_bundle(ref, root)
    return stage_bundle(archive, root, expected_sha=ref.sha).sha


def _tracked_files(source: Path) -> list[Path]:
    raw = subprocess.check_output(["git", "ls-files", "-z"], cwd=source)
    return [Path(os.fsdecode(name)) for name in raw.split(b"\0") if name]


def _verify_client_features(client: Path, source: Path) -> None:
    """Fail closed before claiming Bluetooth/Python/Lua support in the manifest."""
    with client.open("rb") as handle:
        header = handle.read(20)
    if len(header) < 20 or header[:5] != b"\x7fELF\x02" or int.from_bytes(header[18:20], "little") != 183:
        raise BundleError("Built client is not a 64-bit AArch64 ELF executable")
    try:
        result = subprocess.run([str(client.resolve()), "--command", "hw version"], cwd=source,
                                capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BundleError(f"Built client feature check failed: {exc}") from exc
    if result.returncode:
        raise BundleError("Built client could not report its offline hw version")
    output = re.sub(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))", "", result.stdout + result.stderr)
    for label in ("Native BT support", "Python script support", "Lua script support"):
        if not re.search(re.escape(label) + r"\.{2,}\s*present\b", output, re.I):
            raise BundleError(f"Built client does not confirm {label}")


def _verify_pm5_recovery(source: Path) -> Path:
    """Check upstream's PM5 recovery image against its two built components."""
    directory = source / "recovery"
    image = directory / "recovery.bin"
    bootrom = directory / "bootrom.bin"
    fullimage = directory / "fullimage.bin"
    try:
        combined = image.read_bytes()
        first = bootrom.read_bytes()
        second = fullimage.read_bytes()
    except OSError as exc:
        raise BundleError(f"PM5 recovery build output is missing: {exc}") from exc
    if (len(first) != 0x4000 or not second or len(combined) > 1024 * 1024
            or combined != first + second):
        raise BundleError("PM5 recovery image does not match its built bootrom and fullimage components")
    return image


def _generate_lua_modules(stage: Path) -> dict[str, dict[str, str]]:
    """Build RRG's untracked Lua modules from pinned inputs in the bundle.

    Upstream's CMakeLists declares these AWK outputs, but a client binary build
    does not necessarily create them. Missing pm3_cmd breaks commands.lua and
    missing mfc_default_keys breaks hf_mf_keycheck.lua. Both inputs and outputs
    are included in the bundle's file hashes.
    """
    if not shutil.which("awk"):
        raise BundleError("awk is required to generate upstream Lua modules")
    generated: dict[str, dict[str, str]] = {}
    for target_name, generator_name, input_name in GENERATED_LUA_MODULES:
        target = stage / target_name
        generator, input_file = stage / generator_name, stage / input_name
        if target.exists():
            raise BundleError(f"Upstream now supplies {target_name}; review generated Lua module")
        if not generator.is_file() or not input_file.is_file():
            raise BundleError(f"Pinned Lua generator or input is missing for {target_name}")
        result = subprocess.run(
            ["awk", "-f", str(generator), str(input_file)],
            cwd=stage / "client", env={**os.environ, "LC_ALL": "C"},
            capture_output=True, check=False,
        )
        if result.returncode or not 100 <= len(result.stdout) <= 1024 * 1024:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise BundleError(f"Failed to generate {target_name}: {detail or 'empty or invalid output'}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(result.stdout)
        generated[target_name] = {
            "generator": generator_name, "generator_sha256": _hash_file(generator),
            "input": input_name, "input_sha256": _hash_file(input_file),
            "sha256": _hash_file(target),
        }

    smoke = stage / "client/luascripts/pm0_ci_generated_lua.lua"
    if smoke.exists():
        raise BundleError("Upstream now supplies the generated Lua smoke script")
    smoke.write_text(
        "local commands = require('pm3_cmd')\n"
        "local keys = require('mfc_default_keys')\n"
        "assert(type(commands) == 'table' and next(commands) ~= nil)\n"
        "assert(type(keys) == 'table' and #keys > 0)\n"
        "print('PM0_GENERATED_LUA_OK')\n", encoding="utf-8",
    )
    try:
        result = subprocess.run(
            [str(stage / "client/proxmark3"), "--incognito", "-f", "-c",
             "script run pm0_ci_generated_lua.lua"],
            cwd=stage, capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BundleError(f"Generated Lua smoke failed: {exc}") from exc
    finally:
        smoke.unlink()
    output = result.stdout + "\n" + result.stderr
    if (result.returncode or "PM0_GENERATED_LUA_OK" not in output
            or re.search(r"(?mi)^\[-\]\s*error\b", output)):
        raise BundleError("Generated Lua modules did not load in the pinned client")
    return generated


def _finalize_catalog(stage: Path, channel: str) -> None:
    """Reindex the complete staged client before its files are hashed.

    CI's earlier catalog describes the upstream checkout. The staged bundle
    also contains generated Lua modules, the graphics helper, and reviewed
    PyAmiibo files, so that earlier script inventory is incomplete. Keep the
    original command set and require every staged script file to be indexed.
    """
    from .catalog import build_catalog, load_catalog

    stage = Path(stage).resolve()
    try:
        initial = load_catalog(stage / CATALOG, stage)
        rebuilt = build_catalog(stage / "client/proxmark3", stage)
        original_commands = {entry.path for entry in initial.entries if entry.kind == "command"}
        commands = [entry for entry in rebuilt.entries if entry.kind == "command"]
        if not original_commands or {entry.path for entry in commands} != original_commands:
            raise BundleError("Final client command catalog differs from the upstream preflight")
        if len(commands) != len(original_commands):
            raise BundleError("Final client command catalog contains duplicate paths")
        if rebuilt.missing_fulltext and (channel != "stable" or len(rebuilt.missing_fulltext) > 25):
            raise BundleError(f"Final client lacks full help for {len(rebuilt.missing_fulltext)} commands")
        expected_scripts = {
            path.relative_to(stage / "client" / folder).as_posix(): path.relative_to(stage).as_posix()
            for folder, suffix in (("luascripts", ".lua"), ("cmdscripts", ".cmd"),
                                   ("pyscripts", ".py"))
            for path in (stage / "client" / folder).rglob("*")
            if path.is_file() and path.suffix.lower() == suffix
        }
        scripts = [entry for entry in rebuilt.entries if entry.kind == "script"]
        actual_scripts = {entry.path: entry.source_file.relative_to(stage).as_posix()
                          for entry in scripts if entry.source_file is not None}
        if actual_scripts != expected_scripts or len(scripts) != len(expected_scripts):
            raise BundleError("Final script catalog differs from staged script files")
        rebuilt.save(stage / CATALOG, stage)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        raise BundleError(f"Could not finalize staged command catalog: {exc}") from exc


def build_bundle(source: Path, profiles: dict[str, Path], out: Path,
                 ref: releases.SourceRef, *, legacy_probe_source: Path | None = None) -> Path:
    """Assemble a CI bundle from one client checkout and isolated firmware builds."""
    source, out = Path(source), Path(out)
    if set(profiles) != set(PROFILES):
        raise BundleError("All three firmware profiles are required")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip().lower() != ref.sha:
        raise BundleError("Client checkout is not at the selected upstream SHA")
    _verify_client_features(source / "client" / "proxmark3", source)
    out.mkdir(parents=True, exist_ok=True)
    stage = out / f".bundle-{uuid4().hex}"
    stage.mkdir()
    try:
        for relative in _tracked_files(source):
            src = source / relative
            if src.is_dir():
                continue
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if src.is_symlink():
                resolved = src.resolve()
                if not resolved.is_relative_to(source.resolve()):
                    raise BundleError(f"Upstream symlink leaves source tree: {relative}")
                shutil.copy2(resolved, target)
            else:
                shutil.copy2(src, target)
        for relative in (Path("client/proxmark3"), Path(CATALOG)):
            src = source / relative
            if not src.is_file():
                raise BundleError(f"Missing built client component: {relative}")
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        generated_lua = _generate_lua_modules(stage)
        for name in CPU_TOOL_BINARIES:
            src = source / name
            if not src.is_file() or not os.access(src, os.X_OK):
                raise BundleError(f"Missing built CPU recovery tool: {name}")
            with src.open("rb") as handle:
                header = handle.read(20)
            if len(header) < 20 or header[:5] != b"\x7fELF\x02" or int.from_bytes(header[18:20], "little") != 183:
                raise BundleError(f"CPU recovery tool is not an AArch64 ELF: {name}")
            target = stage / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        if legacy_probe_source is not None:
            legacy_probe_source = Path(legacy_probe_source)
            actual_sha = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=legacy_probe_source, text=True).strip().lower()
            if actual_sha != LEGACY_RDV4_SOURCE_SHA:
                raise BundleError("RDV4 legacy probe checkout differs from the pinned RRG release")
            binary = legacy_probe_source / "client/proxmark3"
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise BundleError("RDV4 legacy read-only probe client is missing")
            with binary.open("rb") as handle:
                header = handle.read(20)
            if (len(header) < 20 or header[:5] != b"\x7fELF\x02"
                    or int.from_bytes(header[18:20], "little") != 183):
                raise BundleError("RDV4 legacy probe client is not an AArch64 ELF")
            target = stage / LEGACY_RDV4_PROBE
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(binary, target)
        from patches.apply_scripts import apply as apply_scripts
        try:
            apply_scripts(stage)
        except (OSError, RuntimeError) as exc:
            raise BundleError(f"Could not adapt upstream scripts: {exc}") from exc
        tune_stream = "PM0: expose value samples" in (stage / TUNE_STREAM_SOURCE).read_text(encoding="utf-8")
        bootloader_probe = "PM0_BOOTLOADER_PROBE" in (stage / BOOTLOADER_PROBE_SOURCE).read_text(encoding="utf-8")
        theremin_embedded = "PM0: use the current device owned by this embedded client session" in (
            stage / THEREMIN_SCRIPT).read_text(encoding="utf-8")
        if tune_stream != theremin_embedded or (not tune_stream and ref.channel != "stable"):
            raise BundleError("Client checkout lacks the reviewed PM0 theremin stream adaptation")
        patch_root = Path(__file__).resolve().parents[1] / "patches"
        graphics_helper = patch_root / "pm0_script_graphics.py"
        if (stage / SCRIPT_GRAPHICS_HELPER).exists():
            raise BundleError("Upstream now supplies a PM0 graphics helper; review adaptation")
        shutil.copy2(graphics_helper, stage / SCRIPT_GRAPHICS_HELPER)
        vendor_root = Path(__file__).resolve().parents[1] / "vendor" / "pyamiibo-0.2"
        vendor_archive = vendor_root.parent / "pyamiibo-0.2.tar.gz"
        if not vendor_archive.is_file() or _hash_file(vendor_archive) != PYAMIIBO_SOURCE_SHA256:
            raise BundleError("Reviewed PyAmiibo source archive is missing or changed")
        archive_target = stage / PYAMIIBO_ARCHIVE
        archive_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(vendor_archive, archive_target)
        for target_name, digest in VENDOR_AMIIBO_HASHES.items():
            relative = Path(target_name).relative_to("client/pyscripts")
            source_name = Path("LICENSE.txt") if relative.name == "LICENSE.txt" else relative
            vendor_source = vendor_root / source_name
            if not vendor_source.is_file() or _hash_file(vendor_source) != digest:
                raise BundleError(f"Reviewed PyAmiibo source is missing or changed: {source_name}")
            vendor_target = stage / target_name
            if vendor_target.exists():
                raise BundleError(f"Upstream now supplies {target_name}; review vendoring")
            vendor_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(vendor_source, vendor_target)
        profile_manifest: dict[str, dict[str, str | None]] = {}
        for name, source_dir in profiles.items():
            source_dir = Path(source_dir)
            if subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source_dir, text=True).strip().lower() != ref.sha:
                raise BundleError(f"Firmware checkout {name} is at a different commit")
            platform, extras = PROFILES[name]
            profile_manifest[name] = {"platform": platform, "extras": extras}
            for component, upstream_path in (("bootrom", "bootrom/obj/bootrom.elf"),
                                             ("fullimage", "armsrc/obj/fullimage.elf")):
                src = source_dir / upstream_path
                if not src.is_file():
                    raise BundleError(f"Missing {name} {component} at {upstream_path}")
                relative = Path("pm0-firmware") / name / f"{component}.elf"
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, target)
                profile_manifest[name][component] = relative.as_posix()
        recovery = _verify_pm5_recovery(Path(profiles["pm5"]))
        recovery_target = stage / PM5_RECOVERY_IMAGE
        recovery_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(recovery, recovery_target)
        profile_manifest["pm5"]["recovery"] = PM5_RECOVERY_IMAGE
        bwm_available = (stage / BWM_IMAGE).is_file()
        sidecar_available = (stage / BWM_SHA512).is_file()
        if bwm_available != sidecar_available or (not bwm_available and ref.channel != "stable"):
            raise BundleError("Pinned upstream source lacks a matching PM5 BWM image and SHA-512 sidecar")
        fpga_available = (stage / PM5_FPGA_IMAGE).is_file()
        if not fpga_available and ref.channel != "stable":
            raise BundleError("Pinned upstream source lacks the PM5 FPGA comparison resource")
        no_bwm_flag = "--no-bwm" in (stage / "client/src/proxmark3.c").read_text(encoding="utf-8")
        if not no_bwm_flag and ref.channel != "stable":
            raise BundleError("Pinned upstream client lacks the PM5 BWM flash suppression flag")
        profile_manifest["pm5"]["bwm"] = BWM_IMAGE if bwm_available else None
        profile_manifest["pm5"]["bwm_sha512"] = BWM_SHA512 if bwm_available else None
        profile_manifest["pm5"]["fpga"] = PM5_FPGA_IMAGE if fpga_available else None
        if bwm_available:
            _verify_bwm_sidecar(stage)
        patch = Path(__file__).resolve().parents[1] / "patches" / "guidummy_pm0.cpp"
        if not patch.is_file() or _hash_file(stage / GRAPH_BRIDGE) != _hash_file(patch):
            raise BundleError("Client checkout does not contain the reviewed PM0 graphics bridge")
        _finalize_catalog(stage, ref.channel)
        files = {p.relative_to(stage).as_posix(): _hash_file(p)
                 for p in stage.rglob("*") if p.is_file()}
        manifest = {
            "schema": 1,
            "source": {"repository": SOURCE_REPO, "sha": ref.sha, "ref": ref.ref,
                       "channel": ref.channel},
            "features": {"bluetooth": True, "python_scripts": True, "graphics_bridge": True,
                         "theremin_stream": tune_stream, "rdv4_bootloader_probe": bootloader_probe,
                         "pm5_bwm_firmware": bwm_available,
                         "pm5_fpga_resource": fpga_available, "pm5_recovery_image": True,
                         "pm5_no_bwm_flash_flag": no_bwm_flag},
            "build": {"architecture": "arm64", "baseline": "debian-trixie"},
            "adaptations": {"graphics_bridge": {"path": GRAPH_BRIDGE,
                                               "sha256": files[GRAPH_BRIDGE],
                                               "source": "PM0 patches/guidummy_pm0.cpp"},
                            "cuda_tool_lookup": {"path": RECOVERY_SCRIPT,
                                                 "sha256": files[RECOVERY_SCRIPT],
                                                 "source": "PM0 patches/apply_scripts.py"},
                            "battery_graph_display": {"path": BATTERY_GRAPH_SCRIPT,
                                                      "sha256": files[BATTERY_GRAPH_SCRIPT],
                                                      "source": "PM0 patches/apply_scripts.py"},
                            "script_graphics_helper": {"path": SCRIPT_GRAPHICS_HELPER,
                                                       "sha256": files[SCRIPT_GRAPHICS_HELPER],
                                                       "source": "PM0 patches/pm0_script_graphics.py"}},
            "vendored": {"pyamiibo": {"version": "0.2",
                                      "source": "https://pypi.org/project/pyamiibo/0.2/",
                                      "archive": PYAMIIBO_ARCHIVE,
                                      "source_sha256": PYAMIIBO_SOURCE_SHA256}},
            "profiles": profile_manifest,
            "tool_binaries": list(CPU_TOOL_BINARIES),
            "generated_lua": generated_lua,
            "files": files,
        }
        if legacy_probe_source is not None:
            manifest["legacy_rdv4_probe"] = {
                "path": LEGACY_RDV4_PROBE, "repository": SOURCE_REPO,
                "source_sha": LEGACY_RDV4_SOURCE_SHA, "capabilities_version": 7,
            }
        if tune_stream:
            manifest["adaptations"]["tune_value_stream"] = {
                "path": TUNE_STREAM_SOURCE, "sha256": files[TUNE_STREAM_SOURCE],
                "source": "PM0 patches/apply_tune_stream.py"}
            manifest["adaptations"]["theremin_embedded_client"] = {
                "path": THEREMIN_SCRIPT, "sha256": files[THEREMIN_SCRIPT],
                "source": "PM0 patches/apply_scripts.py"}
        if bootloader_probe:
            manifest["adaptations"]["rdv4_bootloader_probe"] = {
                "path": BOOTLOADER_PROBE_SOURCE, "sha256": files[BOOTLOADER_PROBE_SOURCE],
                "source": "PM0 patches/apply_bootloader_probe.py"}
        (stage / MANIFEST).write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        filename = f"pm0-bundle-{ref.sha}-arm64.tar.gz"
        archive = out / filename
        with tarfile.open(archive, "w:gz") as tar:
            for path in sorted(stage.rglob("*")):
                relative = path.relative_to(stage).as_posix()
                tar.add(path, arcname=relative, recursive=False)
        (out / (filename + ".sha256")).write_text(f"{_hash_file(archive)}  {filename}\n", encoding="ascii")
        return archive
    finally:
        if stage.is_dir() and stage.parent.resolve() == out.resolve():
            shutil.rmtree(stage)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Install a pinned PM0 upstream client bundle")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true")
    group.add_argument("--rollback", action="store_true")
    group.add_argument("--check", action="store_true")
    group.add_argument("--activate", metavar="SHA", help="activate a previously staged bundle")
    parser.add_argument("--channel", choices=releases.CHANNELS, default="master")
    parser.add_argument("--bundle", type=Path, help="install a local CI bundle and .sha256 sidecar")
    parser.add_argument("--port", help="prove candidate client compatibility with a connected device")
    parser.add_argument("--offline-select", action="store_true", help="explicitly activate without a connected device")
    args = parser.parse_args(argv)
    try:
        if args.status:
            print(status())
        elif args.rollback:
            print(f"Selected previous client {rollback()[:12]}")
        elif args.check:
            ref = check(args.channel)
            print(f"{ref.channel}: {ref.ref} ({ref.sha})")
        elif args.activate:
            info = activate_bundle(args.activate, port=args.port, explicit=args.offline_select)
            print(f"Activated upstream client {info.sha[:12]}")
        else:
            sha = update(channel=args.channel, bundle_path=args.bundle)
            print(f"Staged upstream client {sha[:12]}; select it after a live device handshake")
            print("The device firmware has not been changed.")
        return 0
    except (BundleError, releases.ReleaseUnavailable, OSError, URLError, ValueError) as exc:
        print(f"PM0 update failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
