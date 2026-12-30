"""Offline bundle verification and update staging tests."""

from contextlib import nullcontext
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile
import tempfile
import unittest
from unittest import mock

from pm0 import updater
from pm0.catalog import Catalog, CommandEntry, load_catalog


SHA = "a" * 40


def make_bundle(folder: Path, *, sha: str = SHA, catalog: bytes = b"{}",
                generated_lua: bool = False) -> Path:
    root = folder / "payload"
    bwm = b"bwm"
    files = {"client/proxmark3": b"#!/bin/sh\nexit 0\n", "pm0-catalog.json": catalog,
             "client/resources/fpga_pm5.bin": b"fpga", updater.BWM_IMAGE: bwm,
             updater.BWM_SHA512: f"{hashlib.sha512(bwm).hexdigest()}  proxmark5_ble_wifi_module.bin\n".encode(),
             updater.GRAPH_BRIDGE: b"// PM0_GRAPH_SOCKET\n",
             updater.PM5_RECOVERY_IMAGE: b"recovery"}
    profiles = {}
    for profile, (platform, extras) in updater.PROFILES.items():
        profiles[profile] = {"platform": platform, "extras": extras}
        for component in ("bootrom", "fullimage"):
            rel = f"pm0-firmware/{profile}/{component}.elf"
            files[rel] = f"{profile}-{component}".encode()
            profiles[profile][component] = rel
    profiles["pm5"]["bwm"] = updater.BWM_IMAGE
    profiles["pm5"]["bwm_sha512"] = updater.BWM_SHA512
    profiles["pm5"]["recovery"] = updater.PM5_RECOVERY_IMAGE
    if generated_lua:
        for target, generator, input_name in updater.GENERATED_LUA_MODULES:
            for name in (target, generator, input_name):
                files[name] = name.encode("utf-8")
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
    (root / "client/proxmark3").chmod(0o755)
    manifest = {
        "schema": 1,
        "source": {"repository": updater.SOURCE_REPO, "sha": sha, "ref": "master", "channel": "master"},
        "features": {"bluetooth": True, "python_scripts": True, "graphics_bridge": True,
                     "pm5_recovery_image": True},
        "build": {"architecture": "arm64", "baseline": "debian-trixie"},
        "adaptations": {"graphics_bridge": {"path": updater.GRAPH_BRIDGE,
                                           "sha256": hashlib.sha256(files[updater.GRAPH_BRIDGE]).hexdigest(),
                                           "source": "PM0 patches/guidummy_pm0.cpp"}},
        "profiles": profiles,
        "files": {name: hashlib.sha256(body).hexdigest() for name, body in files.items()},
    }
    if generated_lua:
        manifest["generated_lua"] = {
            target: {
                "generator": generator,
                "generator_sha256": manifest["files"][generator],
                "input": input_name,
                "input_sha256": manifest["files"][input_name],
                "sha256": manifest["files"][target],
            }
            for target, generator, input_name in updater.GENERATED_LUA_MODULES
        }
    (root / updater.MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    archive = folder / f"pm0-bundle-{sha}-arm64.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in root.rglob("*"):
            tar.add(path, path.relative_to(root).as_posix(), recursive=False)
    (folder / (archive.name + ".sha256")).write_text(
        f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n", encoding="ascii")
    return archive


class UpdaterTests(unittest.TestCase):
    def test_final_catalog_indexes_every_staged_script_before_manifest_hashing(self):
        with tempfile.TemporaryDirectory() as temp:
            stage = Path(temp)
            original_files = [(stage / f"client/luascripts/base_{i:03}.lua", f"base_{i:03}.lua")
                              for i in range(124)]
            additions = [(stage / "client/pyscripts/_pm0_graphics.py", "_pm0_graphics.py")]
            additions += [(stage / f"client/pyscripts/amiibo/{name}.py", f"amiibo/{name}.py")
                          for name in ("__init__", "cli", "crypto", "keys", "ntag")]
            files = original_files + additions
            for path, _ in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("pass", encoding="utf-8")
            command = CommandEntry("help", "Help", "help\navailable offline: yes")
            original = Catalog((command, *(CommandEntry(name, "Script", "script run", "script", None, path)
                                         for path, name in original_files)))
            cached = stage / updater.CATALOG
            original.save(cached, stage)
            before = cached.read_bytes()
            rebuilt = Catalog((command, *(CommandEntry(
                name, "Script", "script run", "script", None, path)
                for path, name in files)))
            with mock.patch("pm0.catalog.build_catalog", return_value=rebuilt) as build:
                updater._finalize_catalog(stage, "master")
            build.assert_called_once_with(stage / "client/proxmark3", stage)
            final = load_catalog(cached, stage)
            self.assertNotEqual(before, cached.read_bytes())
            self.assertEqual(sum(item.kind == "script" for item in original.entries), 124)
            self.assertEqual(sum(item.kind == "script" for item in final.entries), 130)
            self.assertEqual({item.source_file for item in final.entries if item.kind == "script"},
                             {path for path, _ in files})

            for broken, message in (
                (Catalog(rebuilt.entries[:-1]), "script catalog differs"),
                (Catalog((command, CommandEntry("wrong.lua", "Script", "script run",
                                                "script", None, files[0][0]),
                          *rebuilt.entries[2:])), "script catalog differs"),
                (Catalog(rebuilt.entries, ("help",)), "lacks full help"),
                (Catalog((CommandEntry("other", "Other", "other"), *rebuilt.entries[1:])),
                 "command catalog differs"),
            ):
                with self.subTest(message=message), mock.patch("pm0.catalog.build_catalog",
                                                         return_value=broken):
                    with self.assertRaisesRegex(updater.BundleError, message):
                        updater._finalize_catalog(stage, "master")

            with mock.patch("pm0.catalog.build_catalog",
                            return_value=Catalog(rebuilt.entries, ("help",))):
                updater._finalize_catalog(stage, "stable")
            self.assertEqual(load_catalog(cached, stage).missing_fulltext, ("help",))
            with mock.patch("pm0.catalog.build_catalog",
                            return_value=Catalog(rebuilt.entries, tuple(f"missing_{i}" for i in range(26)))):
                with self.assertRaisesRegex(updater.BundleError, "lacks full help"):
                    updater._finalize_catalog(stage, "stable")

    def test_generated_lua_provenance_must_match_the_file_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            root = folder / "payload"
            manifest_path = root / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["generated_lua"] = {}
            for target, generator, input_name in updater.GENERATED_LUA_MODULES:
                for name in (target, generator, input_name):
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(name.encode("utf-8"))
                    manifest["files"][name] = hashlib.sha256(path.read_bytes()).hexdigest()
                manifest["generated_lua"][target] = {
                    "generator": generator,
                    "generator_sha256": manifest["files"][generator],
                    "input": input_name,
                    "input_sha256": manifest["files"][input_name],
                    "sha256": manifest["files"][target],
                }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(updater.load_manifest(root, verify_files=True).sha, SHA)

            target = updater.GENERATED_LUA_MODULES[0][0]
            manifest["generated_lua"][target]["input_sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "generated Lua provenance"):
                updater.load_manifest(root, verify_files=True)

    def test_legacy_rdv4_probe_requires_exact_release_and_hashed_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            root = folder / "payload"
            binary = root / updater.LEGACY_RDV4_PROBE
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_bytes(b"legacy v7 fixture")
            manifest_path = root / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["files"][updater.LEGACY_RDV4_PROBE] = hashlib.sha256(binary.read_bytes()).hexdigest()
            manifest["legacy_rdv4_probe"] = {
                "path": updater.LEGACY_RDV4_PROBE,
                "repository": updater.SOURCE_REPO,
                "source_sha": updater.LEGACY_RDV4_SOURCE_SHA,
                "capabilities_version": 7,
            }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(updater.load_manifest(root, verify_files=True).legacy_rdv4_probe, binary)
            if os.name == "posix":
                binary.chmod(0o644)
                archive = folder / "legacy-no-exec.tar.gz"
                with tarfile.open(archive, "w:gz") as tar:
                    for path in root.rglob("*"):
                        tar.add(path, path.relative_to(root).as_posix(), recursive=False)
                with self.assertRaisesRegex(updater.BundleError, "read-only probe client is not executable"):
                    updater.extract_bundle(archive, folder / "no-exec")
                self.assertFalse((folder / "no-exec").exists())
            manifest["legacy_rdv4_probe"]["source_sha"] = "0" * 40
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "legacy probe provenance"):
                updater.load_manifest(root)
            manifest["legacy_rdv4_probe"]["source_sha"] = updater.LEGACY_RDV4_SOURCE_SHA
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            binary.write_bytes(b"changed binary")
            with self.assertRaisesRegex(updater.BundleError, "SHA-256 mismatch"):
                updater.load_manifest(root, verify_files=True)

    def test_missing_install_reports_status(self):
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(updater, "SYSTEM_BUNDLES", Path(temp) / "system"):
                self.assertIn("Current: not installed", updater.status(Path(temp) / "user"))

    def test_extract_verifies_files_and_expected_upstream_sha(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            info = updater.extract_bundle(archive, folder / "extracted", expected_sha=SHA)
            self.assertEqual(info.sha, SHA)
            self.assertEqual(info.manifest["profiles"]["pm5"]["extras"], "BWM")
            (folder / "extracted/pm0-catalog.json").write_text("tampered", encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "SHA-256 mismatch"):
                updater.load_manifest(folder / "extracted", verify_files=True)

    def test_wrong_upstream_sha_removes_failed_extraction(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            destination = folder / "bad"
            with self.assertRaisesRegex(updater.BundleError, "selected upstream revision"):
                updater.extract_bundle(archive, destination, expected_sha="b" * 40)
            self.assertFalse(destination.exists())

    def test_bwm_sha512_mismatch_is_rejected_even_with_valid_file_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            root = folder / "extracted"
            updater.extract_bundle(archive, root)
            sidecar = root / updater.BWM_SHA512
            sidecar.write_text("0" * 128 + "  proxmark5_ble_wifi_module.bin\n", encoding="ascii")
            manifest_path = root / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["files"][updater.BWM_SHA512] = hashlib.sha256(sidecar.read_bytes()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "SHA-512"):
                updater.load_manifest(root, verify_files=True)

    def test_stable_bundle_records_missing_pm5_optional_resources(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            root = folder / "payload"
            manifest_path = root / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["source"]["channel"] = "stable"
            client_source = root / "client/src/proxmark3.c"
            client_source.write_text("/* stable client flasher */\n", encoding="utf-8")
            manifest["files"]["client/src/proxmark3.c"] = hashlib.sha256(client_source.read_bytes()).hexdigest()
            for path in (updater.BWM_IMAGE, updater.BWM_SHA512, updater.PM5_FPGA_IMAGE):
                (root / path).unlink()
                del manifest["files"][path]
            manifest["profiles"]["pm5"].update(bwm=None, bwm_sha512=None, fpga=None)
            manifest["features"].update(pm5_bwm_firmware=False, pm5_fpga_resource=False,
                                         pm5_no_bwm_flash_flag=False)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            info = updater.load_manifest(root, verify_files=True)
            self.assertIsNone(info.manifest["profiles"]["pm5"]["bwm"])
            self.assertIsNone(info.manifest["profiles"]["pm5"]["fpga"])

            manifest["features"]["pm5_bwm_firmware"] = True
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "capability disagrees"):
                updater.load_manifest(root)

            manifest["features"]["pm5_bwm_firmware"] = False
            manifest["features"]["pm5_no_bwm_flash_flag"] = True
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "pinned client source"):
                updater.load_manifest(root, verify_files=True)

            manifest["features"]["pm5_no_bwm_flash_flag"] = False
            manifest["source"]["channel"] = "master"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "missing its BWM image"):
                updater.load_manifest(root)

    def test_pm5_recovery_image_is_pinned_in_new_bundle_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            root = folder / "payload"
            image = root / updater.PM5_RECOVERY_IMAGE
            image.write_bytes(b"bootrom-fullimage")
            manifest_path = root / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["profiles"]["pm5"]["recovery"] = updater.PM5_RECOVERY_IMAGE
            manifest["features"]["pm5_recovery_image"] = True
            manifest["files"][updater.PM5_RECOVERY_IMAGE] = hashlib.sha256(image.read_bytes()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            updater.load_manifest(root, verify_files=True)

            image.write_bytes(b"different")
            with self.assertRaisesRegex(updater.BundleError, "SHA-256 mismatch"):
                updater.load_manifest(root, verify_files=True)
            image.write_bytes(b"bootrom-fullimage")
            manifest["profiles"]["pm5"].pop("recovery")
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "invalid recovery image path"):
                updater.load_manifest(root)

    def test_pm5_recovery_build_requires_exact_component_composition(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp)
            directory = source / "recovery"
            directory.mkdir()
            bootrom = b"\xff" * 0x4000
            (directory / "bootrom.bin").write_bytes(bootrom)
            (directory / "fullimage.bin").write_bytes(b"fullimage")
            image = directory / "recovery.bin"
            image.write_bytes(bootrom + b"fullimage")
            self.assertEqual(updater._verify_pm5_recovery(source), image)
            image.write_bytes(bootrom + b"wrong")
            with self.assertRaisesRegex(updater.BundleError, "does not match"):
                updater._verify_pm5_recovery(source)
            (directory / "fullimage.bin").write_bytes(b"x" * (1024 * 1024))
            image.write_bytes(bootrom + b"x" * (1024 * 1024))
            with self.assertRaisesRegex(updater.BundleError, "does not match"):
                updater._verify_pm5_recovery(source)

    def test_advertised_cpu_tools_must_be_present_in_file_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            make_bundle(root)
            payload = root / "payload"
            manifest_path = payload / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["tool_binaries"] = list(updater.CPU_TOOL_BINARIES)
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "missing required client, catalog, firmware, or tool files"):
                updater.load_manifest(payload)

    def test_vendored_amiibo_must_match_reviewed_source_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            payload = folder / "payload"
            manifest_path = payload / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["vendored"] = {"pyamiibo": {"version": "0.2",
                                                "source_sha256": updater.PYAMIIBO_SOURCE_SHA256}}
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "PyAmiibo source differs"):
                updater.load_manifest(payload)

    def test_theremin_stream_manifest_requires_both_checked_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            payload = folder / "payload"
            manifest_path = payload / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["adaptations"]["tune_value_stream"] = {
                "path": updater.TUNE_STREAM_SOURCE,
                "sha256": "0" * 64,
                "source": "PM0 patches/apply_tune_stream.py",
            }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "missing a PM0 theremin stream component"):
                updater.load_manifest(payload)

    def test_theremin_stream_capability_matches_adaptation_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            payload = folder / "payload"
            manifest_path = payload / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["features"]["theremin_stream"] = False
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            self.assertFalse(updater.load_manifest(payload).manifest["features"]["theremin_stream"])
            manifest["features"]["theremin_stream"] = True
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "feature disagrees"):
                updater.load_manifest(payload)

    def test_archive_path_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = folder / "evil.tar.gz"
            with tarfile.open(archive, "w:gz") as tar:
                data = b"evil"
                entry = tarfile.TarInfo("../outside")
                entry.size = len(data)
                tar.addfile(entry, io.BytesIO(data))
            with self.assertRaisesRegex(updater.BundleError, "Unsafe bundle path"):
                updater.extract_bundle(archive, folder / "unpacked")
            self.assertFalse((folder / "outside").exists())

    def test_local_update_stages_without_activation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            user = folder / "user"
            user.mkdir()
            with mock.patch.object(updater, "_lock", lambda _: nullcontext()), \
                 mock.patch.object(updater, "SYSTEM_BUNDLES", folder / "system"), \
                 mock.patch.object(updater, "check", side_effect=AssertionError("network lookup")) as check:
                self.assertEqual(updater.update(user, bundle_path=archive), SHA)
                check.assert_not_called()
                self.assertFalse((user / "current").exists())
                self.assertIn(SHA[:12], updater.status(user))
                with self.assertRaisesRegex(updater.BundleError, "explicit offline selection"):
                    updater.activate_bundle(SHA, user)

    def test_local_update_requires_adjacent_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            Path(str(archive) + ".sha256").unlink()
            with self.assertRaisesRegex(updater.BundleError, "missing its SHA-256 sidecar"):
                updater.update(folder / "user", bundle_path=archive)
            self.assertFalse((folder / "user" / "versions").exists())

    def test_local_update_rejects_archive_with_wrong_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            Path(str(archive) + ".sha256").write_text(
                "0" * 64 + f"  {archive.name}\n", encoding="ascii")
            with self.assertRaisesRegex(updater.BundleError, "SHA-256 mismatch"):
                updater.update(folder / "user", bundle_path=archive)

    def test_local_update_rejects_unbound_or_malformed_sidecar(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            sidecar = Path(str(archive) + ".sha256")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            for body in ("", digest, digest + "  different.tar.gz\n",
                         digest + f"  {archive.name}\n" + digest + f"  {archive.name}\n",
                         "x" * 257):
                with self.subTest(body=body[:20]):
                    sidecar.write_text(body, encoding="ascii")
                    with self.assertRaises(updater.BundleError):
                        updater.update(folder / "user", bundle_path=archive)
                    self.assertFalse((folder / "user" / "versions").exists())
            sidecar.write_text(digest + f" *{archive.name}\n", encoding="ascii")
            self.assertEqual(updater._read_sha256_sidecar(sidecar, archive.name), digest)

    def test_new_pm0_build_stages_immutable_candidate_at_same_upstream_sha(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            first = make_bundle(folder / "first")
            second = make_bundle(folder / "second", catalog=b'{"pm0_build":2}')
            user = folder / "user"
            user.mkdir()
            with mock.patch.object(updater, "_lock", lambda _: nullcontext()):
                first_info = updater.stage_bundle(first, user)
                second_info = updater.stage_bundle(second, user)
            self.assertEqual((first_info.path / updater.CATALOG).read_bytes(), b"{}")
            self.assertEqual((second_info.path / updater.CATALOG).read_bytes(), b'{"pm0_build":2}')
            self.assertNotEqual(first_info.path, second_info.path)
            self.assertEqual(updater._candidate_path(user / "versions", SHA), second_info.path)
            self.assertEqual(updater.staged_candidates(user), [(SHA, second_info.path)])
            self.assertIn(SHA[:12], updater.status(user))

    @unittest.skipIf(os.name != "posix", "atomic symlink replacement is POSIX-specific")
    def test_same_sha_refresh_preserves_selection_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            first = make_bundle(folder / "first")
            second = make_bundle(folder / "second", catalog=b'{"pm0_build":2}')
            user = folder / "user"
            user.mkdir()
            with mock.patch.object(updater, "_lock", lambda _: nullcontext()), \
                 mock.patch.object(updater, "SYSTEM_BUNDLES", folder / "system"):
                updater.stage_bundle(first, user)
                updater.activate_bundle(SHA, user, explicit=True)
                second_info = updater.stage_bundle(second, user)
                self.assertEqual((updater.active_bundle(user).path / updater.CATALOG).read_bytes(), b"{}")
                self.assertEqual((user / "versions" / SHA / updater.CATALOG).read_bytes(),
                                 b"{}")
                self.assertEqual((second_info.path / updater.CATALOG).read_bytes(),
                                 b'{"pm0_build":2}')
                self.assertIn(SHA[:12], updater.status(user))
                self.assertEqual(updater.staged_candidates(user), [(SHA, second_info.path)])
                from pm0.flash import FlashError
                with mock.patch("pm0.flash.probe_device", side_effect=FlashError("handshake failed")):
                    with self.assertRaisesRegex(updater.BundleError, "handshake failed"):
                        updater.activate_bundle(SHA, user, port="/dev/ttyACM0")
                self.assertEqual((updater.active_bundle(user).path / updater.CATALOG).read_bytes(), b"{}")
                self.assertIsNone(updater._user_link(user, "previous"))
                updater.activate_bundle(SHA, user, explicit=True)
                self.assertEqual((updater.active_bundle(user).path / updater.CATALOG).read_bytes(),
                                 b'{"pm0_build":2}')
                self.assertEqual(updater.staged_candidates(user), [])
                self.assertEqual(updater.rollback(user), SHA)
                self.assertEqual((updater.active_bundle(user).path / updater.CATALOG).read_bytes(), b"{}")

    def test_online_update_fetches_new_pm0_build_at_same_upstream_sha(self):
        ref = updater.releases.SourceRef("master", SHA, "master", "Development master")
        active = updater.BundleInfo(SHA, "master", "master", Path("/unused"), {})
        with mock.patch.object(updater, "check", return_value=ref), \
             mock.patch.object(updater, "active_bundle", return_value=active), \
             mock.patch.object(updater, "_remote_bundle", return_value=Path("/new.tar.gz")) as remote, \
             mock.patch.object(updater, "stage_bundle", return_value=active) as stage:
            self.assertEqual(updater.update(Path("/unused")), SHA)
        remote.assert_called_once_with(ref, Path("/unused"))
        stage.assert_called_once_with(Path("/new.tar.gz"), Path("/unused"), expected_sha=SHA)

    def test_online_bundle_rejects_sidecar_for_other_archive_before_download(self):
        ref = updater.releases.SourceRef("master", SHA, "master", "Development master")
        name = f"pm0-bundle-{SHA}-arm64.tar.gz"
        release = {"assets": [
            {"name": name, "browser_download_url": "https://example.test/archive"},
            {"name": name + ".sha256", "browser_download_url": "https://example.test/digest"},
        ]}

        def download(url, destination, *, max_bytes):
            if url != "https://example.test/digest":
                raise AssertionError("Archive download started before validating its sidecar")
            destination.write_text("a" * 64 + "  other.tar.gz\n", encoding="ascii")

        with tempfile.TemporaryDirectory() as temp, \
             mock.patch.object(updater, "_api_json", return_value=release), \
             mock.patch.object(updater, "_download", side_effect=download) as fetched:
            with self.assertRaisesRegex(updater.BundleError, "must name the selected archive"):
                updater._remote_bundle(ref, Path(temp))
            fetched.assert_called_once()
            self.assertFalse((Path(temp) / "downloads" / name).exists())

    @unittest.skipIf(os.name != "posix", "atomic symlink replacement is POSIX-specific")
    def test_activation_of_legacy_rdv4_uses_verified_candidate_probe(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            payload = folder / "payload"
            binary = payload / updater.LEGACY_RDV4_PROBE
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_bytes(b"pinned v7 client fixture")
            binary.chmod(0o755)
            manifest_path = payload / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["legacy_rdv4_probe"] = {
                "path": updater.LEGACY_RDV4_PROBE, "repository": updater.SOURCE_REPO,
                "source_sha": updater.LEGACY_RDV4_SOURCE_SHA, "capabilities_version": 7,
            }
            manifest["files"][updater.LEGACY_RDV4_PROBE] = hashlib.sha256(binary.read_bytes()).hexdigest()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with tarfile.open(archive, "w:gz") as tar:
                for path in payload.rglob("*"):
                    tar.add(path, path.relative_to(payload).as_posix(), recursive=False)
            user = folder / "user"
            # Exercise the real POSIX lock: it creates a new user data root
            # before stage_bundle creates its versions directory.
            with mock.patch.object(updater, "SYSTEM_BUNDLES", folder / "system"):
                updater.stage_bundle(archive, user)
                self.assertTrue((user / "versions").is_dir())
                with mock.patch("pm0.flash.probe_device", return_value=object()) as probe:
                    activated = updater.activate_bundle(SHA, user, port="/dev/ttyACM0")
                self.assertEqual(activated.sha, SHA)
                self.assertEqual(probe.call_args.args, (activated.client, "/dev/ttyACM0"))
                self.assertEqual(probe.call_args.kwargs["legacy_rdv4_bundle"].manifest,
                                 activated.manifest)
                self.assertEqual(updater.active_bundle(user).sha, SHA)

    def test_system_bundle_fallback(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            system = folder / "system" / "current"
            system.parent.mkdir()
            (folder / "payload").rename(system)
            with mock.patch.object(updater, "SYSTEM_BUNDLES", folder / "system"):
                info = updater.active_bundle(folder / "user")
            self.assertIsNotNone(info)
            self.assertTrue(info.system)
            self.assertEqual(info.sha, SHA)

    def test_system_rollback_validates_before_removing_user_selection(self):
        # Mock only the POSIX lock/link lookup so this regression also runs on
        # Windows. The system manifest and its file hashes are read for real.
        for damage in ("manifest", "client", None):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as temp:
                folder = Path(temp)
                make_bundle(folder)
                system = folder / "system" / "current"
                system.parent.mkdir()
                (folder / "payload").rename(system)
                user = folder / "user"
                user.mkdir()
                selection = user / "current"
                selection.write_text("existing user selection", encoding="utf-8")
                if damage == "manifest":
                    (system / updater.MANIFEST).write_text("{}", encoding="utf-8")
                elif damage == "client":
                    (system / "client/proxmark3").write_bytes(b"damaged client")

                def selected(_root, name):
                    return user / "versions" / ("b" * 40) if name == "current" else None

                with mock.patch.object(updater, "_lock", lambda _: nullcontext()), \
                     mock.patch.object(updater, "_user_link", side_effect=selected), \
                     mock.patch.object(updater, "SYSTEM_BUNDLES", system.parent):
                    if damage:
                        with self.assertRaises(updater.BundleError):
                            updater.rollback(user)
                        self.assertEqual(selection.read_text(), "existing user selection")
                    else:
                        self.assertEqual(updater.rollback(user), SHA)
                        self.assertFalse(selection.exists())

    @unittest.skipIf(os.name != "posix", "atomic directory symlink replacement is POSIX-specific")
    def test_failed_candidate_handshake_preserves_active_client_and_rollback(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            first_dir, second_dir = folder / "first", folder / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            first = make_bundle(first_dir)
            second_sha = "b" * 40
            second = make_bundle(second_dir, sha=second_sha)
            user = folder / "user"
            user.mkdir()
            with mock.patch.object(updater, "_lock", lambda _: nullcontext()), \
                 mock.patch.object(updater, "SYSTEM_BUNDLES", folder / "system"):
                updater.stage_bundle(first, user)
                updater.stage_bundle(second, user)
                updater.activate_bundle(SHA, user, explicit=True)
                from pm0.flash import FlashError
                with mock.patch("pm0.flash.probe_device", side_effect=FlashError("incompatible")):
                    with self.assertRaisesRegex(updater.BundleError, "handshake"):
                        updater.activate_bundle(second_sha, user, port="/dev/ttyACM0")
                self.assertEqual(updater.active_bundle(user).sha, SHA)
                with mock.patch("pm0.flash.probe_device", return_value=object()):
                    updater.activate_bundle(second_sha, user, port="/dev/ttyACM0")
                self.assertEqual(updater.active_bundle(user).sha, second_sha)
                self.assertEqual(updater.rollback(user), SHA)
                self.assertEqual(updater.active_bundle(user).sha, SHA)


if __name__ == "__main__":
    unittest.main()
