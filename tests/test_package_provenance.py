"""Package provenance checks using an offline bundle and a simulated dpkg extraction."""

import hashlib
import json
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
