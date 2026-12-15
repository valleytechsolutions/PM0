"""Verify an embedded ARM64 package against its exact upstream bundle and PM0 source.

This runs after ``tools/build_deb.py`` on a Debian ARM64 builder. It writes a
small provenance record for the private build artifact; it never publishes an
asset or connects to a Proxmark.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pm0 import __version__
from pm0.updater import GENERATED_LUA_MODULES, MANIFEST, SOURCE_REPO, load_manifest


_SHA1 = re.compile(r"[0-9a-f]{40}\Z")
MIN_VERIFY_STAGE_BYTES = 512 * 1024 * 1024


class PackageVerificationError(RuntimeError):
    """A package or one of its claimed inputs differs from the reviewed build."""


def _require_generated_lua(manifest: dict) -> None:
    generated = manifest.get("generated_lua")
    if not isinstance(generated, dict) or set(generated) != {
            name for name, _, _ in GENERATED_LUA_MODULES}:
        raise PackageVerificationError("Embedded bundle lacks generated upstream Lua modules")


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def _checked_sidecar(path: Path) -> str:
    sidecar = path.with_name(path.name + ".sha256")
    try:
        body = sidecar.read_text(encoding="ascii")
    except (OSError, UnicodeError) as exc:
        raise PackageVerificationError(f"Missing or unreadable checksum for {path.name}") from exc
    match = re.fullmatch(r"([0-9a-f]{64})  ([^\r\n]+)\n", body)
    if match is None or match.group(2) != path.name:
        raise PackageVerificationError(f"Invalid checksum sidecar for {path.name}")
    actual = _digest(path)
    if actual != match.group(1):
        raise PackageVerificationError(f"Checksum mismatch for {path.name}")
    return actual


def _control_fields(raw: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    current: str | None = None
    for line in raw.splitlines():
        if line.startswith((" ", "\t")):
            if current is not None:
                fields[current] += " " + line.strip()
            continue
        key, separator, value = line.partition(":")
        if separator:
            fields[key] = value.strip()
            current = key
        else:
            current = None
    return fields


def _archive_manifest(archive: Path) -> bytes:
    with tarfile.open(archive, "r:gz") as stream:
        members = [member for member in stream if member.name == MANIFEST and member.isfile()]
        if len(members) != 1:
            raise PackageVerificationError("Bundle has no unique manifest")
        handle = stream.extractfile(members[0])
        if handle is None:
            raise PackageVerificationError("Cannot read the bundle manifest")
        with handle:
            return handle.read()


def _version_sources() -> tuple[str, str]:
    listing = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
    version = listing.get("version")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if (not isinstance(version, str) or version != __version__
            or version != project["project"]["version"]):
        raise PackageVerificationError("AppBuilder, pyproject, and PM0 Python versions differ")
    if listing.get("package_name") != "pm0":
        raise PackageVerificationError("AppBuilder package name differs from pm0")
    return version, str(listing["store"]["source_repo"])


def _verify_python_source(installed: Path) -> None:
    source = ROOT / "pm0"
    original = {p.relative_to(source) for p in source.rglob("*.py")}
    packaged = {p.relative_to(installed) for p in installed.rglob("*.py")}
    if original != packaged:
        raise PackageVerificationError("Packaged PM0 Python file inventory differs from checkout")
    for relative in original:
        if _digest(source / relative) != _digest(installed / relative):
            raise PackageVerificationError(f"Packaged PM0 source differs: {relative}")


def _verification_parent(deb: Path) -> Path:
    """Place extracted package data on disk when the default temp volume is small."""
    temporary = Path(tempfile.gettempdir()).resolve()
    required = max(MIN_VERIFY_STAGE_BYTES, deb.stat().st_size * 6)
    if shutil.disk_usage(temporary).free >= required:
        return temporary
    package_directory = deb.parent.resolve()
    if shutil.disk_usage(package_directory).free < required:
        raise PackageVerificationError(
            f"Need at least {required // (1024 * 1024)} MiB free to verify {deb.name} "
            f"in either {temporary} or {package_directory}"
        )
    return package_directory


def verify(bundle: Path, deb: Path, source_ref: Path, pm0_commit: str,
           *, runner=subprocess.run) -> dict[str, object]:
    """Check the .deb, its embedded bundle, and its PM0 Python files."""
    bundle, deb, source_ref = Path(bundle), Path(deb), Path(source_ref)
    if not _SHA1.fullmatch(pm0_commit):
        raise PackageVerificationError("PM0 source commit must be a full lowercase Git SHA")
    version, repository = _version_sources()
    if deb.name != f"pm0_{version}_arm64.deb":
        raise PackageVerificationError("Package file name or version does not match PM0")
    bundle_hash = _checked_sidecar(bundle)
    package_hash = _checked_sidecar(deb)
    ref = json.loads(source_ref.read_text(encoding="utf-8"))
    upstream_sha = ref.get("sha")
    if not isinstance(upstream_sha, str) or not _SHA1.fullmatch(upstream_sha):
        raise PackageVerificationError("Source reference has no full upstream Git SHA")
    if bundle.name != f"pm0-bundle-{upstream_sha}-arm64.tar.gz":
        raise PackageVerificationError("Bundle file name differs from source reference")
    manifest_bytes = _archive_manifest(bundle)
    archive_manifest_hash = hashlib.sha256(manifest_bytes).hexdigest()

    info = runner(["dpkg-deb", "--field", str(deb)],
                  check=True, capture_output=True, text=True)
    control = _control_fields(info.stdout)
    if any(control.get(key) != value for key, value in (
            ("Package", "pm0"), ("Version", version), ("Architecture", "arm64"))):
        raise PackageVerificationError("Debian package identity differs from PM0 listing")
    dependencies = control.get("Depends", "")
    if not all(name in dependencies for name in ("python3 (>= 3.11)", "python3-pil", "bluez")):
        raise PackageVerificationError("Debian package is missing required runtime dependencies")

    with tempfile.TemporaryDirectory(prefix="pm0-package-verify-",
                                     dir=_verification_parent(deb)) as temporary:
        extracted = Path(temporary)
        runner(["dpkg-deb", "--extract", str(deb), str(extracted)], check=True)
        app_root = extracted / "usr/share/APPLaunch/apps/pm0"
        current = app_root / "upstream/current"
        if not current.is_symlink() or current.readlink().as_posix() != upstream_sha:
            raise PackageVerificationError("Package does not select the source-pinned bundle")
        installed_bundle = app_root / "upstream" / upstream_sha
        if not installed_bundle.is_dir():
            raise PackageVerificationError("Embedded source-pinned bundle is missing")
        embedded_manifest = (installed_bundle / MANIFEST).read_bytes()
        if embedded_manifest != manifest_bytes:
            raise PackageVerificationError("Embedded bundle manifest differs from archive")
        selected = load_manifest(installed_bundle, verify_files=True, expected_sha=upstream_sha)
        _require_generated_lua(selected.manifest)
        source = selected.manifest["source"]
        if any(source.get(key) != ref.get(key) for key in ("channel", "ref", "sha")):
            raise PackageVerificationError("Embedded bundle source differs from source-ref.json")
        if source.get("repository") != SOURCE_REPO:
            raise PackageVerificationError("Embedded bundle repository differs from RRG")
        _verify_python_source(app_root / "pm0")
        if not (extracted / "usr/share/APPLaunch/applications/pm0.desktop").is_file():
            raise PackageVerificationError("APPLaunch desktop entry is missing")
        icon = extracted / "usr/share/APPLaunch/share/images/pm0.png"
        if not icon.is_file():
            raise PackageVerificationError("APPLaunch icon is missing")
        if _digest(icon) != _digest(ROOT / "packaging/icon.png"):
            raise PackageVerificationError("Packaged PM0 icon differs from source artwork")
        rules = extracted / "usr/lib/udev/rules.d/pm0.rules"
        if not rules.is_file() or _digest(rules) != _digest(ROOT / "packaging/pm0.rules"):
            raise PackageVerificationError("Packaged USB access rules differ from source")
        for relative in ("etc/systemd/system", "lib/systemd/system", "usr/lib/systemd/system"):
            directory = extracted / relative
            if directory.exists() and any(directory.rglob("*")):
                raise PackageVerificationError("Package unexpectedly installs a system service")

    return {
        "schema": 1,
        "pm0_repository": repository,
        "pm0_commit": pm0_commit,
        "pm0_version": version,
        "upstream_repository": SOURCE_REPO,
        "upstream_channel": ref.get("channel"),
        "upstream_ref": ref.get("ref"),
        "upstream_sha": upstream_sha,
        "bundle_file": bundle.name,
        "bundle_sha256": bundle_hash,
        "bundle_manifest_sha256": archive_manifest_hash,
        "package_file": deb.name,
        "package_sha256": package_hash,
        "package_size": deb.stat().st_size,
        "package_architecture": "arm64",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--deb", type=Path, required=True)
    parser.add_argument("--source-ref", type=Path, required=True)
    parser.add_argument("--pm0-commit", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    record = verify(args.bundle, args.deb, args.source_ref, args.pm0_commit)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(record, sort_keys=True))


if __name__ == "__main__":
    main()
