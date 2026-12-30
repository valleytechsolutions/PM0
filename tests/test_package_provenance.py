"""Package provenance checks using an offline bundle and a simulated dpkg extraction."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pm0 import __version__
from tests.test_updater import SHA, make_bundle
from tools import verify_package


class PackageProvenanceTests(unittest.TestCase):
    def _write_reviewed_support_files(self, extracted):
        for relative, module in {
                "usr/share/APPLaunch/bin/pm0": "pm0",
                "usr/bin/pm0-update": "pm0.updater",
                "usr/bin/pm0-doctor": "pm0.diagnostics",
                "usr/bin/pm0-catalog-audit": "pm0.catalog_audit"}.items():
            path = extracted / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("#!/bin/sh\ncd /usr/share/APPLaunch/apps/pm0 || exit 1\n"
                              f'exec /usr/bin/python3 -m {module} "$@"\n').encode("utf-8"))
            path.chmod(0o755)
        doc = extracted / "usr/share/doc/pm0"
        doc.mkdir(parents=True, exist_ok=True)
        for original, packaged in (("LICENSE", "copyright"), ("LICENSE", "LICENSE"), ("NOTICE.md", "NOTICE.md"),
                                   ("README.md", "README.md")):
            shutil.copy2(verify_package.ROOT / original, doc / packaged)
        shutil.copytree(verify_package.ROOT / "docs", doc / "guide",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (doc / "docs").symlink_to("guide", target_is_directory=True)
        shutil.copytree(verify_package.ROOT / "screenshots", doc / "screenshots")
        (doc / "packaging").mkdir()
        for asset in ("icon.svg", "icon.png", "icon-4096.png"):
            shutil.copy2(verify_package.ROOT / "packaging" / asset, doc / "packaging" / asset)
        vendor_notices = doc / "vendor/pyamiibo-0.2"
        vendor_notices.mkdir(parents=True)
        for name in ("LICENSE.txt", "PM0-PROVENANCE.md"):
            shutil.copy2(verify_package.ROOT / "vendor/pyamiibo-0.2" / name, vendor_notices / name)

    def test_launchers_require_reviewed_target_and_argument_forwarding(self):
        installed = self.root / "launcher-fixture"
        self._write_reviewed_support_files(installed)
        hashes = verify_package._verify_launchers(installed)
        self.assertEqual(set(hashes), {"usr/share/APPLaunch/bin/pm0", "usr/bin/pm0-update",
                                      "usr/bin/pm0-doctor", "usr/bin/pm0-catalog-audit"})
        for relative in hashes:
            path = installed / relative
            original = path.read_bytes()
            with self.subTest(launcher=relative, mutation="wrong module"):
                path.write_bytes(original.replace(b"python3 -m pm0", b"python3 -m unexpected"))
                with self.assertRaisesRegex(verify_package.PackageVerificationError, "launcher differs"):
                    verify_package._verify_launchers(installed)
            with self.subTest(launcher=relative, mutation="lost arguments"):
                path.write_bytes(original.replace(b' "$@"', b""))
                with self.assertRaisesRegex(verify_package.PackageVerificationError, "launcher differs"):
                    verify_package._verify_launchers(installed)
            with self.subTest(launcher=relative, mutation="missing"):
                path.unlink()
                with self.assertRaisesRegex(verify_package.PackageVerificationError, "launcher is missing"):
                    verify_package._verify_launchers(installed)
            path.write_bytes(original)
            path.chmod(0o755)

    @unittest.skipUnless(os.name == "posix", "Unix executable permissions require a POSIX host")
    def test_launcher_without_executable_permissions_is_rejected(self):
        installed = self.root / "permission-fixture"
        self._write_reviewed_support_files(installed)
        (installed / "usr/bin/pm0-doctor").chmod(0o644)
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "launcher permissions"):
            verify_package._verify_launchers(installed)

    def test_launchers_reject_symbolic_links_even_with_matching_bytes(self):
        installed = self.root / "symlink-fixture"
        self._write_reviewed_support_files(installed)
        launcher = installed / "usr/bin/pm0-doctor"
        original = installed / "original-launcher"
        original.write_bytes(launcher.read_bytes())
        launcher.unlink()
        launcher.symlink_to(original)
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "launcher is missing or a symbolic link"):
            verify_package._verify_launchers(installed)

    def test_offline_readme_credits_and_guide_require_exact_inventory_and_bytes(self):
        installed = self.root / "documentation-fixture"
        self._write_reviewed_support_files(installed)
        doc = installed / "usr/share/doc/pm0"
        hashes = verify_package._verify_offline_documentation(installed)
        self.assertEqual(hashes["README.md"], verify_package._digest(verify_package.ROOT / "README.md"))
        guide = next(name for name in hashes if name.startswith("guide/"))
        screenshot = next(name for name in hashes if name.startswith("screenshots/"))
        for relative in ("README.md", "NOTICE.md", "copyright", "LICENSE", guide, screenshot, "packaging/icon.svg",
                         "vendor/pyamiibo-0.2/LICENSE.txt", "vendor/pyamiibo-0.2/PM0-PROVENANCE.md"):
            path = doc / relative
            original = path.read_bytes()
            with self.subTest(document=relative, mutation="changed"):
                path.write_bytes(original + b"\nUnreviewed change\n")
                with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation differs from source"):
                    verify_package._verify_offline_documentation(installed)
            with self.subTest(document=relative, mutation="missing"):
                path.unlink()
                with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation file inventory"):
                    verify_package._verify_offline_documentation(installed)
            path.write_bytes(original)
        (doc / "unreviewed.md").write_text("This was not in the reviewed source.")
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation file inventory"):
            verify_package._verify_offline_documentation(installed)

    def test_offline_docs_alias_requires_exact_relative_target(self):
        installed = self.root / "alias-fixture"
        self._write_reviewed_support_files(installed)
        doc = installed / "usr/share/doc/pm0"
        alias = doc / "docs"
        alias.unlink()
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation alias differs"):
            verify_package._verify_offline_documentation(installed)
        for target in ("screenshots", str(doc / "guide")):
            with self.subTest(target=target):
                alias.symlink_to(target, target_is_directory=True)
                with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation alias differs"):
                    verify_package._verify_offline_documentation(installed)
                alias.unlink()
        alias.mkdir()
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation alias differs"):
            verify_package._verify_offline_documentation(installed)

    def test_offline_guide_rejects_symlinked_files(self):
        installed = self.root / "guide-symlink-fixture"
        self._write_reviewed_support_files(installed)
        guide = installed / "usr/share/doc/pm0/guide"
        document = next(path for path in guide.rglob("*") if path.is_file())
        original = installed / "outside-guide.md"
        original.write_bytes(document.read_bytes())
        document.unlink()
        document.symlink_to(original)
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "documentation contains a symbolic link"):
            verify_package._verify_offline_documentation(installed)

    def test_new_package_requires_both_generated_lua_modules(self):
        from pm0.updater import GENERATED_LUA_MODULES

        with self.assertRaisesRegex(verify_package.PackageVerificationError, "generated upstream Lua"):
            verify_package._require_generated_lua({})
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "generated upstream Lua"):
            verify_package._require_generated_lua({
                "generated_lua": {GENERATED_LUA_MODULES[0][0]: {}}
            })
        verify_package._require_generated_lua({
            "generated_lua": {name: {} for name, _, _ in GENERATED_LUA_MODULES}
        })

    def test_debian_control_continuation_keeps_runtime_dependencies(self):
        fields = verify_package._control_fields(
            "Package: pm0\nDepends: python3 (>= 3.11), python3-pil,\n bluez, libreadline8t64\n")
        self.assertEqual(fields["Depends"],
                         "python3 (>= 3.11), python3-pil, bluez, libreadline8t64")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bundle = make_bundle(self.root, generated_lua=True)
        self.deb = self.root / f"pm0_{__version__}_arm64.deb"
        self.deb.write_bytes(b"package fixture")
        self.deb.with_name(self.deb.name + ".sha256").write_text(
            f"{hashlib.sha256(self.deb.read_bytes()).hexdigest()}  {self.deb.name}\n",
            encoding="ascii",
        )
        self.ref = self.root / "source-ref.json"
        self.ref.write_text(json.dumps({"sha": SHA, "ref": "master", "channel": "master"}),
                            encoding="utf-8")

    def test_sidecar_rejects_changed_archive_and_wrong_name(self):
        self.assertEqual(verify_package._checked_sidecar(self.bundle),
                         hashlib.sha256(self.bundle.read_bytes()).hexdigest())
        self.bundle.write_bytes(self.bundle.read_bytes() + b"tampered")
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "Checksum mismatch"):
            verify_package._checked_sidecar(self.bundle)
        self.bundle.with_name(self.bundle.name + ".sha256").write_text(
            "0" * 64 + "  another-file.tar.gz\n", encoding="ascii")
        with self.assertRaisesRegex(verify_package.PackageVerificationError, "Invalid checksum sidecar"):
            verify_package._checked_sidecar(self.bundle)

    def test_verification_uses_package_volume_when_tmpfs_is_too_small(self):
        tiny_tmp = self.root / "tiny-tmp"
        tiny_tmp.mkdir()

        def free_space(path):
            free_mib = 128 if Path(path) == tiny_tmp else 1024
            return SimpleNamespace(free=free_mib * 1024 * 1024)

        with patch("tools.verify_package.tempfile.gettempdir", return_value=str(tiny_tmp)), \
             patch("tools.verify_package.shutil.disk_usage", side_effect=free_space):
            self.assertEqual(verify_package._verification_parent(self.deb), self.root)

            extracted = []

            def run(argv, **kwargs):
                if argv[1] == "--field":
                    return subprocess.CompletedProcess(
                        argv, 0,
                        f"Package: pm0\nVersion: {__version__}\nArchitecture: arm64\n"
                        "Depends: python3 (>= 3.11), python3-pil, bluez\n", "")
                self.assertEqual(argv[1], "--extract")
                extracted.append(Path(argv[-1]))
                self.assertEqual(extracted[-1].parent, self.root)
                self.assertTrue(extracted[-1].is_dir())
                raise RuntimeError("simulated extraction failure")

            with self.assertRaisesRegex(RuntimeError, "simulated extraction failure"):
                verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40,
                                      runner=run)

        self.assertEqual(len(extracted), 1)
        self.assertFalse(extracted[0].exists())

        with patch("tools.verify_package.tempfile.gettempdir", return_value=str(tiny_tmp)), \
             patch("tools.verify_package.shutil.disk_usage",
                   return_value=SimpleNamespace(free=128 * 1024 * 1024)):
            with self.assertRaisesRegex(verify_package.PackageVerificationError,
                                        "Need at least 512 MiB free"):
                verify_package._verification_parent(self.deb)

    def test_rejects_debian_metadata_mismatch_before_extraction(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0,
                                               "Package: pm0\nVersion: 0.0.0\nArchitecture: arm64\n", "")

        with self.assertRaisesRegex(verify_package.PackageVerificationError, "Debian package identity"):
            verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40, runner=run)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][1], "--field")

    def test_embedded_bundle_and_python_source_must_match(self):
        def extracted_runner(*, alter_source=False, alter_manifest=False,
                             alter_icon=False, alter_rules=False):
            def run(argv, **kwargs):
                if argv[1] == "--field":
                    return subprocess.CompletedProcess(
                        argv, 0,
                        f"Package: pm0\nVersion: {__version__}\nArchitecture: arm64\n"
                        "Depends: python3 (>= 3.11), python3-pil, bluez\n", "")
                self.assertEqual(argv[1], "--extract")
                extracted = Path(argv[-1])
                app = extracted / "usr/share/APPLaunch/apps/pm0"
                upstream = app / "upstream"
                shutil.copytree(self.root / "payload", upstream / SHA)
                (upstream / "current").symlink_to(SHA, target_is_directory=True)
                if alter_manifest:
                    manifest = upstream / SHA / "pm0-manifest.json"
                    manifest.write_bytes(manifest.read_bytes() + b" ")
                shutil.copytree(verify_package.ROOT / "pm0", app / "pm0")
                if alter_source:
                    (app / "pm0/app.py").write_bytes(b"tampered Python source")
                desktop = extracted / "usr/share/APPLaunch/applications/pm0.desktop"
                desktop.parent.mkdir(parents=True)
                desktop.write_text("[Desktop Entry]\nName=PM-Zero\n")
                icon = extracted / "usr/share/APPLaunch/share/images/pm0.png"
                icon.parent.mkdir(parents=True)
                shutil.copy2(verify_package.ROOT / "packaging/icon.png", icon)
                if alter_icon:
                    icon.write_bytes(b"altered icon")
                rules = extracted / "usr/lib/udev/rules.d/pm0.rules"
                rules.parent.mkdir(parents=True)
                shutil.copy2(verify_package.ROOT / "packaging/pm0.rules", rules)
                if alter_rules:
                    rules.write_bytes(b"altered rules")
                self._write_reviewed_support_files(extracted)
                return subprocess.CompletedProcess(argv, 0, "", "")
            return run

        # This test supplies an extracted package through its fake runner. Keep
        # its provenance checks independent of the host's actual /tmp capacity.
        with patch("tools.verify_package.shutil.disk_usage",
                   return_value=SimpleNamespace(free=1024 * 1024 * 1024)):
            verified = verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40,
                                             runner=extracted_runner())
            self.assertEqual(verified["upstream_sha"], SHA)
            self.assertEqual(verified["pm0_version"], __version__)
            self.assertIn("usr/bin/pm0-doctor", verified["launcher_sha256"])
            self.assertEqual(verified["documentation_sha256"]["README.md"],
                             verify_package._digest(verify_package.ROOT / "README.md"))
            self.assertEqual(verified["documentation_symlinks"], {"docs": "guide"})
            self.assertEqual(verified["package_sha256"],
                             hashlib.sha256(self.deb.read_bytes()).hexdigest())
            self.assertEqual(verified["bundle_manifest_sha256"],
                             hashlib.sha256((self.root / "payload/pm0-manifest.json").read_bytes()).hexdigest())
            with self.assertRaisesRegex(verify_package.PackageVerificationError, "Packaged PM0 source differs"):
                verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40,
                                      runner=extracted_runner(alter_source=True))
            with self.assertRaisesRegex(verify_package.PackageVerificationError, "Embedded bundle manifest differs"):
                verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40,
                                      runner=extracted_runner(alter_manifest=True))
            with self.assertRaisesRegex(verify_package.PackageVerificationError, "icon differs"):
                verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40,
                                      runner=extracted_runner(alter_icon=True))
            with self.assertRaisesRegex(verify_package.PackageVerificationError, "USB access rules differ"):
                verify_package.verify(self.bundle, self.deb, self.ref, "b" * 40,
                                      runner=extracted_runner(alter_rules=True))


if __name__ == "__main__":
    unittest.main()
