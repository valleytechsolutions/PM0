#!/usr/bin/env python3
"""Build a Cardputer Zero launcher package from this source tree on Linux."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
APPROOT = Path("usr/share/APPLaunch")
SCRIPT_RUNTIME_PACKAGES = (
    "python3-bitarray",
    "python3-bleak",
    "python3-cryptography",
    "python3-matplotlib",
    "python3-numpy",
    "python3-pyaudio",
    "python3-pycryptodome",
    "python3-requests",
)
MIN_BUNDLE_STAGE_BYTES = 512 * 1024 * 1024
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _write(path: Path, content: str, executable: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755 if executable else 0o644)


def _installed_size(stage: Path) -> int:
    """Estimate the installed payload in KiB, excluding Debian control data.

    Count links themselves rather than their targets so the current-bundle
    and documentation aliases do not count their content twice.
    """
    size = 0
    for path in stage.rglob("*"):
        if path.relative_to(stage).parts[0] == "DEBIAN":
            continue
        size += 1 if path.is_symlink() or path.is_dir() else (path.stat().st_size + 1023) // 1024
    return size


def _runtime_dependencies(client: Path, helpers: Iterable[Path] = ()) -> str:
    """Resolve Debian library packages for the client and bundled helpers."""
    if platform.machine().lower() not in {"aarch64", "arm64"}:
        raise RuntimeError("Build an embedded ARM64 PM0 package on an ARM64 Debian runner")
    if not shutil.which("dpkg-shlibdeps"):
        raise RuntimeError("dpkg-shlibdeps is required for an embedded client; install dpkg-dev")
    with tempfile.TemporaryDirectory(prefix="pm0-shlibdeps-") as temporary:
        root = Path(temporary)
        _write(root / "debian/control",
               "Source: pm0\nSection: utils\nPriority: optional\n"
               "Maintainer: Valleytech Custom Solutions <alarqawi@valleytechsolutions.tech>\n"
               "Standards-Version: 4.7.0\n\n"
               "Package: pm0\nArchitecture: arm64\nDepends: ${shlibs:Depends}\n"
               "Description: Proxmark client for Cardputer Zero\n")
        binaries = (client, *helpers)
        arguments = ["dpkg-shlibdeps", "-O"]
        for binary in binaries:
            arguments.extend(("-e", str(binary)))
        result = subprocess.run(arguments,
                                cwd=root, check=True, capture_output=True, text=True)
    fields = [line.partition("=")[2].strip() for line in result.stdout.splitlines()
              if line.startswith("shlibs:Depends=")]
    if len(fields) != 1 or not fields[0]:
        raise RuntimeError("dpkg-shlibdeps did not report runtime dependencies")
    return fields[0]


def _staging_parent(out: Path, bundle: Path | None) -> Path:
    """Keep a bundled build off a small /tmp tmpfs when it cannot fit.

    The Cardputer's /tmp can be much smaller than the extracted upstream tree.
    Use the explicit output directory as a fallback, so the caller controls the
    storage volume and cleanup can verify its exact parent.
    """
    temporary = Path(tempfile.gettempdir()).resolve()
    if bundle is None:
        return temporary
    required = max(MIN_BUNDLE_STAGE_BYTES, Path(bundle).stat().st_size * 6)
    if shutil.disk_usage(temporary).free >= required:
        return temporary
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(out).free < required:
        raise RuntimeError(
            f"Need at least {required // (1024 * 1024)} MiB free for the embedded PM0 build "
            f"in either {temporary} or {out}"
        )
    return out


def build(out: Path, bundle: Path | None = None, *, compression: str = "xz") -> Path:
    if compression not in {"xz", "gzip"}:
        raise ValueError("Package compression must be xz or gzip")
    manifest = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
    name, version = manifest["package_name"], manifest["version"]
    if not shutil.which("dpkg-deb"):
        raise RuntimeError("dpkg-deb is required; build on Linux")
    staging_parent = _staging_parent(out, bundle)
    stage = Path(tempfile.mkdtemp(prefix="pm0-deb-", dir=staging_parent))
    stage.chmod(0o755)
    try:
        app = stage / APPROOT / "apps" / name
        shutil.copytree(ROOT / "pm0", app / "pm0", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        _write(
            stage / APPROOT / "bin" / name,
            "#!/bin/sh\ncd /usr/share/APPLaunch/apps/pm0 || exit 1\nexec /usr/bin/python3 -m pm0 \"$@\"\n",
            True,
        )
        for command, module in (("pm0-update", "updater"), ("pm0-doctor", "diagnostics"),
                                ("pm0-catalog-audit", "catalog_audit")):
            _write(stage / f"usr/bin/{command}",
                   f"#!/bin/sh\ncd /usr/share/APPLaunch/apps/pm0 || exit 1\nexec /usr/bin/python3 -m pm0.{module} \"$@\"\n",
                   True)
        _write(
            stage / APPROOT / "applications" / f"{name}.desktop",
            "[Desktop Entry]\nName=PM-Zero\nExec=/usr/share/APPLaunch/bin/pm0\nTerminal=false\n"
            "Sysplause=true\nIcon=share/images/pm0.png\nType=Application\n",
        )
        icon = ROOT / "packaging" / "icon.png"
        if not icon.is_file():
            raise RuntimeError("Missing packaging/icon.png; run tools/make_icon.py")
        images = stage / APPROOT / "share" / "images"
        images.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, images / "pm0.png")
        rules = stage / "usr/lib/udev/rules.d"
        rules.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "packaging/pm0.rules", rules / "pm0.rules")
        architecture = "all"
        library_dependencies = ""
        if bundle is not None:
            from pm0.updater import extract_bundle

            destination = app / "upstream" / "staged"
            info = extract_bundle(bundle, destination)
            sha = info.sha
            destination.rename(destination.parent / sha)
            (destination.parent / "current").symlink_to(sha, target_is_directory=True)
            architecture = "arm64"
            installed = destination.parent / sha
            helper_names = list(info.manifest.get("tool_binaries", ()))
            if info.legacy_rdv4_probe is not None:
                helper_names.append(info.manifest["legacy_rdv4_probe"]["path"])
            helpers = (installed / name for name in helper_names)
            library_dependencies = ", " + _runtime_dependencies(installed / "client/proxmark3", helpers)
        doc = stage / "usr/share/doc" / name
        doc.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / "LICENSE", doc / "copyright")
        shutil.copy2(ROOT / "LICENSE", doc / "LICENSE")
        shutil.copy2(ROOT / "NOTICE.md", doc / "NOTICE.md")
        # Ship the same instructions offline instead of requiring the wiki.
        shutil.copy2(ROOT / "README.md", doc / "README.md")
        shutil.copytree(ROOT / "docs", doc / "guide", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (doc / "docs").symlink_to("guide", target_is_directory=True)
        shutil.copytree(ROOT / "screenshots", doc / "screenshots")
        branding = doc / "packaging"
        branding.mkdir()
        for asset in ("icon.svg", "icon.png", "icon-4096.png"):
            shutil.copy2(ROOT / "packaging" / asset, branding / asset)
        vendor_notices = doc / "vendor/pyamiibo-0.2"
        vendor_notices.mkdir(parents=True)
        for notice in ("LICENSE.txt", "PM0-PROVENANCE.md"):
            shutil.copy2(ROOT / "vendor/pyamiibo-0.2" / notice, vendor_notices / notice)
        control = stage / "DEBIAN" / "control"
        script_dependencies = ", ".join(SCRIPT_RUNTIME_PACKAGES) if bundle is not None else ""
        if script_dependencies:
            script_dependencies = ", " + script_dependencies
        _write(
            control,
            f"Package: {name}\nVersion: {version}\nArchitecture: {architecture}\n"
            f"Installed-Size: {_installed_size(stage)}\n"
            "Maintainer: Valleytech Custom Solutions <alarqawi@valleytechsolutions.tech>\n"
            f"Depends: python3 (>= 3.11), python3-pil, bluez{script_dependencies}{library_dependencies}\n"
            "Section: APPLaunch\nPriority: optional\n"
            "Description: Cardputer Zero interface for Proxmark devices\n"
            " Runs the RfidResearchGroup Proxmark3 Linux client with a searchable catalog and guided device workflows.\n",
        )
        out.mkdir(parents=True, exist_ok=True)
        deb = out / f"{name}_{version}_{architecture}.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", f"-Z{compression}", "-b", str(stage), str(deb)], check=True)
        digest = hashlib.sha256()
        with deb.open("rb") as package:
            for block in iter(lambda: package.read(1024 * 1024), b""):
                digest.update(block)
        (out / f"{deb.name}.sha256").write_text(f"{digest.hexdigest()}  {deb.name}\n", encoding="ascii")
        return deb
    finally:
        if (stage.is_dir() and not stage.is_symlink()
                and stage.name.startswith("pm0-deb-")
                and stage.resolve().parent == staging_parent.resolve()):
            shutil.rmtree(stage)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=ROOT / "build")
    parser.add_argument("--bundle", type=Path, help="verified PM0 arm64 bundle archive")
    parser.add_argument("--compression", choices=("xz", "gzip"), default="xz",
                        help="Debian data compression; gzip is faster on limited-memory devices")
    args = parser.parse_args()
    print(build(args.out, args.bundle, compression=args.compression))


if __name__ == "__main__":
    main()
