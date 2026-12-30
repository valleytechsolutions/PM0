"""Verify APPLaunch and AppStore packaging metadata."""

import json
import hashlib
from pathlib import Path
import subprocess
import tempfile
import tomllib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from pm0 import __version__
from tools.build_deb import (ROOT, SCRIPT_RUNTIME_PACKAGES, _runtime_dependencies,
                             _staging_parent, _installed_size, build)


class PackagingTests(unittest.TestCase):
    def test_installed_size_counts_payload_but_not_control_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            stage = Path(temporary)
            payload = stage / "usr/share/pm0"
            payload.mkdir(parents=True)
            (payload / "sample.bin").write_bytes(b"x" * 2049)
            (stage / "DEBIAN").mkdir()
            (stage / "DEBIAN/control").write_bytes(b"x" * 10000)
            self.assertEqual(_installed_size(stage), 6)

    def test_bundle_build_uses_output_volume_when_tmpfs_is_too_small(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tiny_tmp = root / "tmp"
            tiny_tmp.mkdir()
            bundle = root / "bundle.tar.gz"
            bundle.write_bytes(b"bundle")
            output = root / "output"

            def free_space(path):
                return SimpleNamespace(free=(128 if Path(path) == tiny_tmp else 1024) * 1024 * 1024)

            with patch("tools.build_deb.tempfile.gettempdir", return_value=str(tiny_tmp)), \
                 patch("tools.build_deb.shutil.disk_usage", side_effect=free_space):
                self.assertEqual(_staging_parent(output, bundle), output.resolve())
                self.assertTrue(output.is_dir())

            with patch("tools.build_deb.tempfile.gettempdir", return_value=str(tiny_tmp)), \
                 patch("tools.build_deb.shutil.disk_usage", return_value=SimpleNamespace(free=128 * 1024 * 1024)):
                with self.assertRaisesRegex(RuntimeError, "Need at least 512 MiB"):
                    _staging_parent(output, bundle)

    def test_launcher_layout_and_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            inspected = []

            def inspect(argv, **kwargs):
                self.assertIn("-Zxz", argv)
                stage = Path(argv[-2])
                prefix = stage / "usr/share/APPLaunch"
                self.assertTrue((prefix / "apps/pm0/pm0/__main__.py").is_file())
                self.assertTrue((prefix / "bin/pm0").is_file())
                self.assertTrue((prefix / "applications/pm0.desktop").is_file())
                self.assertIn("Name=PM-Zero", (prefix / "applications/pm0.desktop").read_text())
                self.assertTrue((prefix / "share/images/pm0.png").is_file())
                self.assertTrue((stage / "usr/bin/pm0-update").is_file())
                for command, module in (("pm0-doctor", "diagnostics"), ("pm0-catalog-audit", "catalog_audit")):
                    self.assertIn(f"python3 -m pm0.{module}", (stage / f"usr/bin/{command}").read_text())
                self.assertTrue((stage / "usr/share/doc/pm0/README.md").is_file())
                self.assertTrue((stage / "usr/share/doc/pm0/guide/ACCEPTANCE.md").is_file())
                self.assertTrue((stage / "usr/share/doc/pm0/packaging/icon-4096.png").is_file())
                self.assertTrue((stage / "usr/lib/udev/rules.d/pm0.rules").is_file())
                control = (stage / "DEBIAN/control").read_text(encoding="utf-8")
                self.assertIn("Depends: python3 (>= 3.11), python3-pil, bluez", control)
                self.assertIn("Architecture: all", control)
                installed_size = next(line.partition(":")[2].strip() for line in control.splitlines()
                                      if line.startswith("Installed-Size:"))
                self.assertGreater(int(installed_size), 0)
                Path(argv[-1]).write_bytes(b"test package")
                inspected.append(True)

            with patch("tools.build_deb.shutil.which", return_value="/usr/bin/dpkg-deb"), patch("tools.build_deb.subprocess.run", side_effect=inspect):
                result = build(Path(temp) / "out")
            self.assertEqual(result.name, f"pm0_{__version__}_all.deb")
            self.assertEqual((result.parent / f"{result.name}.sha256").read_text(encoding="ascii"),
                             f"{hashlib.sha256(b'test package').hexdigest()}  {result.name}\n")
            self.assertTrue(inspected)

    def test_gzip_compression_for_limited_memory_builds(self):
        with tempfile.TemporaryDirectory() as temp:
            def inspect(argv, **kwargs):
                self.assertIn("-Zgzip", argv)
                self.assertEqual(Path(argv[-2]).name[:8], "pm0-deb-")
                Path(argv[-1]).write_bytes(b"gzip package")

            with patch("tools.build_deb.shutil.which", return_value="/usr/bin/dpkg-deb"), \
                 patch("tools.build_deb.subprocess.run", side_effect=inspect):
                result = build(Path(temp) / "out", compression="gzip")
            self.assertEqual(result.name, f"pm0_{__version__}_all.deb")
            self.assertEqual((result.parent / f"{result.name}.sha256").read_text(encoding="ascii"),
                             f"{hashlib.sha256(b'gzip package').hexdigest()}  {result.name}\n")
            with self.assertRaises(ValueError):
                build(Path(temp) / "invalid", compression="none")

    def test_store_metadata_and_images(self):
        manifest = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
        store = manifest["store"]
        self.assertEqual(manifest["package_name"], "pm0")
        self.assertEqual(manifest["app_name"], "PM-Zero")
        self.assertEqual(len(store["share_code"]), 4)
        self.assertEqual(len(store["permissions"]), 7)
        for path in [store["icon"], *store["screenshots"]]:
            self.assertTrue((ROOT / path).is_file(), path)

    def test_store_artwork_meets_appbuilder_dimensions(self):
        # https://github.com/CardputerZero/AppBuilder/blob/main/docs/APP_BUILDER_JSON.md
        manifest = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
        store = manifest["store"]
        self.assertGreaterEqual(len(store["screenshots"]), 1)
        self.assertLessEqual(len(store["screenshots"]), 6)
        for relative_path in store["screenshots"]:
            with self.subTest(screenshot=relative_path), Image.open(ROOT / relative_path) as shot:
                self.assertEqual(shot.format, "PNG")
                self.assertEqual(shot.size, (320, 170))
                shot.verify()
        with Image.open(ROOT / store["icon"]) as icon:
            self.assertEqual(icon.format, "PNG")
            self.assertEqual(icon.width, icon.height)
            self.assertTrue(128 <= icon.width <= 512)
            icon.verify()

    def test_listing_version_matches_python_package(self):
        manifest = json.loads((ROOT / "app-builder.json").read_text(encoding="utf-8"))
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], project["project"]["version"])
        self.assertEqual(manifest["version"], __version__)

    def test_embedded_client_dependencies_come_from_debian_symbols(self):
        output = subprocess.CompletedProcess([], 0, "shlibs:Depends=libc6 (>= 2.38), libreadline8t64 (>= 8.2)\n", "")
        with patch("tools.build_deb.platform.machine", return_value="aarch64"), \
             patch("tools.build_deb.shutil.which", return_value="/usr/bin/dpkg-shlibdeps"), \
             patch("tools.build_deb.subprocess.run", return_value=output) as run:
            depends = _runtime_dependencies(Path("/bundle/client/proxmark3"),
                                            (Path("/bundle/tools/mfulc_des_brute/mfulc_des_brute"),))
        self.assertIn("libreadline8t64", depends)
        self.assertEqual(run.call_args.args[0][:3], ["dpkg-shlibdeps", "-O", "-e"])
        self.assertIn(str(Path("/bundle/tools/mfulc_des_brute/mfulc_des_brute")), run.call_args.args[0])

    def test_script_runtime_package_map_is_covered(self):
        from pm0.catalog import _PYTHON_PACKAGES

        self.assertTrue(set(_PYTHON_PACKAGES.values()).issubset(
            set(SCRIPT_RUNTIME_PACKAGES) | {"python3-pil"}))
        self.assertIn("python3-bleak", SCRIPT_RUNTIME_PACKAGES)


if __name__ == "__main__":
    unittest.main()
