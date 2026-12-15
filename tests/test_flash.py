"""Flash preflight and state machine tests. No device or flasher is launched."""

from pathlib import Path
from dataclasses import replace
import hashlib
import json
import struct
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

from pm0 import flash, updater
from pm0.flash_process import DetachedFlashSession
from pm0.terminal import TerminalEvent
from tests.test_updater import make_bundle


def evidence(model: str, port: str) -> flash.DeviceEvidence:
    uid = "00112233445566778899AABB" if model == "pm5" else None
    return flash.DeviceEvidence(model, port, time.time(), f"Firmware.................. {model}",
                                processor_uid=uid)


def add_legacy_probe(root: Path) -> updater.BundleInfo:
    """Add the pinned v7 read-only binary record to a verified test bundle."""
    binary = root / updater.LEGACY_RDV4_PROBE
    binary.parent.mkdir(parents=True, exist_ok=True)
    binary.write_bytes(b"legacy v7 read-only client fixture")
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
    return updater.load_manifest(root, verify_files=True)


def legacy_fullimage_bundle(root: Path, *, second_address: int = 0x170000) -> updater.BundleInfo:
    """A v7 test bundle with a checked read-only bootloader probe and ARM ELF."""
    add_legacy_probe(root)
    image = root / "pm0-firmware/rdv4/fullimage.elf"
    elf = bytearray(160)
    elf[:7] = b"\x7fELF\x01\x01\x01"
    struct.pack_into("<HHI", elf, 16, 2, 40, 1)
    struct.pack_into("<I", elf, 28, 52)
    struct.pack_into("<HH", elf, 42, 32, 2)
    for index, address in enumerate((0x102000, second_address)):
        struct.pack_into("<IIIIIIII", elf, 52 + index * 32,
                         1, 128 + index * 16, address, address, 16, 16, 5, 4)
    image.write_bytes(elf)
    source = root / updater.BOOTLOADER_PROBE_SOURCE
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text("/* PM0_BOOTLOADER_PROBE fixture */\n", encoding="utf-8")
    manifest_path = root / updater.MANIFEST
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    relative = manifest["profiles"]["rdv4"]["fullimage"]
    manifest["files"][relative] = hashlib.sha256(image.read_bytes()).hexdigest()
    manifest["files"][updater.BOOTLOADER_PROBE_SOURCE] = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest["features"]["rdv4_bootloader_probe"] = True
    manifest["adaptations"]["rdv4_bootloader_probe"] = {
        "path": updater.BOOTLOADER_PROBE_SOURCE,
        "sha256": manifest["files"][updater.BOOTLOADER_PROBE_SOURCE],
        "source": "PM0 patches/apply_bootloader_probe.py",
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return updater.load_manifest(root, verify_files=True)


def legacy_evidence(bundle: updater.BundleInfo, port: str = "/dev/ttyACM0") -> flash.DeviceEvidence:
    return replace(evidence("rdv4", port),
                   usb_product="ProxMark-3", usb_serial="serial-1", usb_generation="usb:1",
                   probe_kind="legacy_rdv4_v7",
                   probe_binary_sha256=bundle.manifest["files"][updater.LEGACY_RDV4_PROBE],
                   legacy_signature_output="Signature............... ( ok )\nGenuine Proxmark3 RDV4 signature detected")


def stable_bundle(folder: Path) -> updater.BundleInfo:
    """Make a validated stable fixture without the PM5 optional resources."""
    make_bundle(folder)
    root = folder / "payload"
    manifest_path = root / updater.MANIFEST
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["source"].update(channel="stable", ref="v4.23346")
    client_source = root / "client/src/proxmark3.c"
    client_source.parent.mkdir(parents=True, exist_ok=True)
    client_source.write_bytes(b"/* stable flasher fixture without a BWM suppression option */\n")
    manifest["files"]["client/src/proxmark3.c"] = hashlib.sha256(client_source.read_bytes()).hexdigest()
    for name in (updater.BWM_IMAGE, updater.BWM_SHA512, updater.PM5_FPGA_IMAGE):
        (root / name).unlink()
        del manifest["files"][name]
    manifest["profiles"]["pm5"].update(bwm=None, bwm_sha512=None, fpga=None)
    manifest["features"].update(pm5_bwm_firmware=False, pm5_fpga_resource=False,
                                pm5_no_bwm_flash_flag=False)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return updater.load_manifest(root, verify_files=True)


def replace_same_sha_fullimage(root: Path) -> None:
    """Simulate a newly built, internally valid bundle for the same source SHA."""
    image = root / "pm0-firmware/pm5/fullimage.elf"
    image.write_bytes(b"new PM0 build of the same upstream commit")
    manifest_path = root / updater.MANIFEST
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["pm0-firmware/pm5/fullimage.elf"] = hashlib.sha256(image.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    updater.load_manifest(root, verify_files=True)


class FakeSession:
    instances = []

    def __init__(self, argv, *, cwd=None):
        self.argv = tuple(argv)
        self.cwd = cwd
        self.events = []
        self.alive = False
        self.__class__.instances.append(self)

    def start(self):
        self.alive = True

    def poll(self):
        events, self.events = self.events, []
        if any(item.kind == "exit" for item in events):
            self.alive = False
        return events

    def send(self, text):
        self.last_input = text

    def interrupt(self):
        self.alive = False

    def close(self):
        self.alive = False


class FlashTests(unittest.TestCase):
    def test_default_detached_session_receives_pinned_bundle_and_live_device_guard(self):
        class GuardOnlySession(DetachedFlashSession):
            def start(self):
                return self

        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "/dev/ttyACM0"
            device = evidence("pm5", port)
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       device, check_access=False)
            job = flash.run_flash(plan, process_factory=GuardOnlySession)
            job.start()
            self.assertEqual(job.session.guard["source_sha"], bundle.sha)
            self.assertEqual(job.session.guard["model"], "pm5")
            self.assertEqual(job.session.guard["mode"], "fullimage")
            self.assertEqual(job.session.guard["port"], port)
            self.assertEqual(job.session.guard["usb_serial"], device.usb_serial)
            self.assertFalse(job.session.guard["bootloader_mode"])

    def test_running_job_accepts_enter_only_after_upstream_confirmation_prompt(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "/dev/ttyACM0"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            FakeSession.instances.clear()
            job = flash.run_flash(plan, process_factory=FakeSession)
            job.start()

            with self.assertRaisesRegex(flash.FlashError, "Wait for the upstream"):
                job.send("\n")
            FakeSession.instances[-1].events = [
                TerminalEvent("output", "\x1b[33mPress ENTER to con"),
                TerminalEvent("output", "tinue or CTRL-C to cancel...\x1b[0m\n"),
            ]
            job.poll()
            self.assertTrue(job.awaiting_prompt)
            with self.assertRaisesRegex(flash.FlashError, "Wait for the upstream"):
                job.send("x")
            job.send("\n")
            self.assertEqual(FakeSession.instances[-1].last_input, "\n")
            self.assertFalse(job.awaiting_prompt)
            with self.assertRaisesRegex(flash.FlashError, "Wait for the upstream"):
                job.send("\n")

    def test_v7_mismatch_uses_only_pinned_read_only_probe(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            replies = [
                subprocess.CompletedProcess([], 1, "", "Capabilities structure version sent by Proxmark3 is not the one expected by this client! (v7 != v13)"),
                subprocess.CompletedProcess([], 0, "[ Model ] Device.................... RDV4\nFirmware.................. RDV4\nARM Bootrom................. Iceman/master/v4.21611-321-gc7b95a94e-suspect", ""),
                subprocess.CompletedProcess([], 0, "Signature............... ( ok )\nGenuine Proxmark3 RDV4 signature detected", ""),
            ]
            calls = []

            def run(argv, **kwargs):
                calls.append(tuple(argv))
                return replies.pop(0)

            device = flash.probe_device(bundle.client, "/dev/ttyACM0",
                                        legacy_rdv4_bundle=bundle, runner=run)
            self.assertEqual(device.model, "rdv4")
            self.assertEqual(device.probe_kind, "legacy_rdv4_v7")
            self.assertEqual(device.probe_binary_sha256,
                             bundle.manifest["files"][updater.LEGACY_RDV4_PROBE])
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[0][-2:], ("--command", "hw version"))
            self.assertEqual(calls[1][-2:], ("--command", "hw version"))
            self.assertEqual(calls[2][-2:], ("--command", "mem info"))
            self.assertEqual(calls[1][0], str(bundle.legacy_rdv4_probe.resolve()))
            self.assertEqual(calls[2][0], str(bundle.legacy_rdv4_probe.resolve()))
            self.assertIn("Genuine Proxmark3 RDV4", device.legacy_signature_output)
            with self.assertRaisesRegex(flash.FlashError, "cannot prove the RDV4 bootloader"):
                flash.prepare_flash(bundle.path, "rdv4", device.port, "fullimage",
                                    device, check_access=False)
            plan = flash.prepare_flash(bundle.path, "rdv4", device.port, "both",
                                       device, check_access=False)
            self.assertEqual([step.label for step in plan.steps], ["bootrom", "fullimage"])
            self.assertTrue(all(step.argv[0] == str(bundle.client) for step in plan.steps))
            self.assertIn("older v7 firmware", " ".join(plan.instructions))

    def test_v7_read_only_probe_retries_once_after_failed_usb_handoff(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            identity = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                       product="ProxMark-3", serial="serial-1")
            replies = iter((
                subprocess.CompletedProcess([], 1, "", "Capabilities structure version (v7 != v13)"),
                subprocess.CompletedProcess([], 1, "", "Temporary USB-CDC handoff failure"),
                subprocess.CompletedProcess([], 0, "Device.................... RDV4", ""),
                subprocess.CompletedProcess([], 0,
                                            "Signature............... ( ok )\n"
                                            "Genuine Proxmark3 RDV4 signature detected", ""),
            ))
            calls = []

            def run(argv, **kwargs):
                calls.append(tuple(argv))
                return next(replies)

            with mock.patch.object(flash, "probe_usb_identity", return_value=identity), \
                 mock.patch.object(flash, "usb_enumeration_generation", return_value="usb:1"), \
                 mock.patch.object(flash.time, "sleep") as delay:
                device = flash.probe_device(bundle.client, "/dev/ttyACM0",
                                            legacy_rdv4_bundle=bundle, runner=run)
            self.assertEqual(device.probe_kind, "legacy_rdv4_v7")
            self.assertEqual(device.usb_serial, "serial-1")
            self.assertEqual([call[-1] for call in calls],
                             ["hw version", "hw version", "hw version", "mem info"])
            self.assertEqual(calls[1], calls[2])
            delay.assert_called_once_with(1.0)

    def test_v7_retry_refuses_changed_usb_serial_or_enumeration(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            identity = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                       product="ProxMark-3", serial="serial-1")
            changed = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                      product="ProxMark-3", serial="serial-2")
            for identities, generations in (
                ([identity, identity, changed], ["usb:1"] * 3),
                ([identity] * 3, ["usb:1", "usb:1", "usb:2"]),
            ):
                with self.subTest(serial=identities[-1].serial, generation=generations[-1]):
                    calls = []

                    def run(argv, **kwargs):
                        calls.append(tuple(argv))
                        return subprocess.CompletedProcess(
                            argv, 1, "", "Capabilities structure version (v7 != v13)"
                            if len(calls) == 1 else "Temporary USB-CDC handoff failure")

                    with mock.patch.object(flash, "probe_usb_identity", side_effect=identities), \
                         mock.patch.object(flash, "usb_enumeration_generation", side_effect=generations), \
                         mock.patch.object(flash.time, "sleep") as delay:
                        with self.assertRaisesRegex(flash.FlashError, "USB identity changed"):
                            flash.probe_device(bundle.client, "/dev/ttyACM0",
                                               legacy_rdv4_bundle=bundle, runner=run)
                    self.assertEqual(len(calls), 2)
                    delay.assert_not_called()

    def test_v7_retry_stops_after_second_read_only_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            identity = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                       product="ProxMark-3", serial="serial-1")
            calls = []

            def run(argv, **kwargs):
                calls.append(tuple(argv))
                return subprocess.CompletedProcess(
                    argv, 1, "", "Capabilities structure version (v7 != v13)"
                    if len(calls) == 1 else "Temporary USB-CDC handoff failure")

            with mock.patch.object(flash, "probe_usb_identity", return_value=identity), \
                 mock.patch.object(flash, "usb_enumeration_generation", return_value="usb:1"), \
                 mock.patch.object(flash.time, "sleep") as delay:
                with self.assertRaisesRegex(flash.FlashError,
                                            "could not complete hw version"):
                    flash.probe_device(bundle.client, "/dev/ttyACM0",
                                       legacy_rdv4_bundle=bundle, runner=run)
            self.assertEqual([call[-1] for call in calls],
                             ["hw version", "hw version", "hw version"])
            delay.assert_called_once_with(1.0)

    def test_live_usb_probe_rejects_reenumeration_or_serial_swap(self):
        with tempfile.TemporaryDirectory() as temp:
            client = Path(temp) / "proxmark3"
            client.write_bytes(b"fixture")
            first = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                    product="PM5", serial="serial-1")
            second = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                     product="PM5", serial="serial-2")

            def read_version(argv, **kwargs):
                return subprocess.CompletedProcess(argv, 0, "Firmware.................. PM5", "")

            missing = SimpleNamespace(vendor_id="9ac4", product_id="4b8f",
                                      product="PM5", serial=None)
            for later_usb, later_generation in ((first, "usb:2"), (second, "usb:1"),
                                                (missing, "usb:1"), (first, None)):
                with self.subTest(serial=later_usb.serial, generation=later_generation), \
                     mock.patch.object(flash, "probe_usb_identity", side_effect=(first, later_usb)), \
                     mock.patch.object(flash, "usb_enumeration_generation",
                                       side_effect=("usb:1", later_generation)):
                    with self.assertRaisesRegex(flash.FlashError, "USB identity changed"):
                        flash.probe_device(client, "/dev/ttyACM0", runner=read_version)
            with mock.patch.object(flash, "probe_usb_identity", side_effect=(missing, first)), \
                 mock.patch.object(flash, "usb_enumeration_generation", side_effect=(None, "usb:1")):
                with self.assertRaisesRegex(flash.FlashError, "USB identity changed"):
                    flash.probe_device(client, "/dev/ttyACM0", runner=read_version)

    def test_read_only_capacity_probe_requires_bootrom_flags_and_512k_cidr(self):
        with tempfile.TemporaryDirectory() as temp:
            client = Path(temp) / "proxmark3"
            client.write_bytes(b"fixture")
            prefix = "PM0_BOOTLOADER_PROBE mode=bootrom "
            suffix = " flash_kib=512 bl_version=1.0.0 bl_major=1 supports_512k=1"

            def run_line(line):
                return flash.probe_bootloader_capacity(
                    client, "/dev/ttyACM0",
                    runner=lambda argv, **kwargs: subprocess.CompletedProcess(argv, 0, line + "\n", ""))

            legacy = run_line(prefix + "flags=0x00000074 chiptype=unknown chiptype_observed=0 "
                              "chipinfo=0x270a0a40" + suffix)
            self.assertEqual(legacy.flash_kib, 512)
            self.assertEqual(legacy.chipinfo, 0x270A0A40)
            self.assertFalse(legacy.chiptype_observed)
            modern = run_line(prefix + "flags=0x00000174 chiptype=0 chiptype_observed=1 "
                              "chipinfo=0x270a0a40" + suffix)
            self.assertTrue(modern.chiptype_observed)
            # Captured from the Cardputer's real bootrom. The client prints its
            # countdown and the probe reply on one line after a carriage return.
            live = ("[=] Session log /home/pi/.proxmark3/logs/log_20261214030443.txt\n"
                    "[+] Waiting for Proxmark3 to appear on /dev/ttyACM0\n"
                    "\r[\\]  60PM0_BOOTLOADER_PROBE mode=bootrom flags=0x000000f5 "
                    "chiptype=unknown chiptype_observed=0 chipinfo=0x270b0a40" + suffix)
            captured = run_line(live)
            self.assertEqual(captured.version, "1.0.0")
            self.assertEqual(captured.flash_kib, 512)
            self.assertEqual(captured.chipinfo, 0x270B0A40)
            for bad in (
                prefix + "flags=0x00000078 chiptype=unknown chiptype_observed=0 chipinfo=0x270a0a40" + suffix,
                prefix + "flags=0x00000034 chiptype=unknown chiptype_observed=0 chipinfo=0x270a0a40" + suffix,
                prefix + "flags=0x00000074 chiptype=0 chiptype_observed=1 chipinfo=0x270a0a40" + suffix,
                prefix + "flags=0x00000074 chiptype=unknown chiptype_observed=0 chipinfo=0x270a0940" + suffix,
                prefix + "flags=0x00000074 chiptype=unknown chiptype_observed=0 chipinfo=0x270a0a40"
                " flash_kib=512 bl_version=0.9.0 bl_major=0 supports_512k=1",
            ):
                with self.subTest(bad=bad), self.assertRaises(flash.FlashError):
                    run_line(bad)
            for bad_prefix in ("noise ", "[\\]  61", "[\\]  600", "[x]  60"):
                with self.subTest(bad_prefix=bad_prefix), self.assertRaises(flash.FlashError):
                    run_line(bad_prefix + prefix + "flags=0x000000f5 "
                             "chiptype=unknown chiptype_observed=0 chipinfo=0x270b0a40" + suffix)
            with self.assertRaises(flash.FlashError):
                run_line(live + "\n" + prefix + "flags=0x000000f5 "
                         "chiptype=unknown chiptype_observed=0 chipinfo=0x270b0a40" + suffix)

    def test_legacy_fullimage_only_requires_checked_layout_and_bootloader_reconnect(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = legacy_fullimage_bundle(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            device = legacy_evidence(bundle)
            plan = flash.prepare_flash(bundle.path, "rdv4", device.port, "fullimage", device,
                                       check_access=False)
            self.assertTrue(plan.legacy_fullimage)
            self.assertEqual(tuple(step.label for step in plan.steps), ("fullimage",))
            self.assertNotIn("--unlock-bootloader", plan.steps[0].argv)
            self.assertIn("bootrom is kept unchanged", " ".join(plan.instructions))
            with self.assertRaisesRegex(flash.FlashError, "read-only 512 KiB bootloader proof"):
                flash.run_flash(plan, process_factory=FakeSession).start()
            with self.assertRaisesRegex(flash.FlashError, "requires a guided fullimage"):
                flash.prepare_flash(bundle.path, "rdv4", device.port, "bootrom", device,
                                    check_access=False)

            boot = flash.BootloaderEvidence("/dev/ttyACM1", time.time(), "ProxMark-3",
                                            "serial-1", "PM3RDV4", "usb:2")
            capacity = flash.BootloaderCapacity("/dev/ttyACM1", time.time(), "1.0.0", 1,
                                                512, 0x74, 0x270A0A40, False)
            FakeSession.instances.clear()
            with mock.patch.object(flash, "probe_bootloader", return_value=boot), \
                 mock.patch.object(flash, "probe_bootloader_capacity", return_value=capacity):
                checked = flash.revalidate_flash_start(plan, "/dev/ttyACM1")
                self.assertFalse(checked.needs_same_device_confirmation)
                job = flash.run_flash(checked.plan, process_factory=FakeSession)
                job.start()
            self.assertEqual(job.state, "running")
            self.assertEqual(len(FakeSession.instances), 1)
            argv = FakeSession.instances[0].argv
            self.assertEqual(argv[argv.index("--port") + 1], "/dev/ttyACM1")
            self.assertNotIn("--unlock-bootloader", argv)
            self.assertEqual(argv.count("--image"), 1)

    def test_legacy_fullimage_fails_when_usb_identity_changes_before_write(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = legacy_fullimage_bundle(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            device = legacy_evidence(bundle)
            plan = flash.prepare_flash(bundle.path, "rdv4", device.port, "fullimage", device,
                                       check_access=False)
            boot = flash.BootloaderEvidence("/dev/ttyACM1", time.time(), "ProxMark-3",
                                            "serial-1", "PM3RDV4", "usb:2")
            changed = replace(boot, usb_generation="usb:3")
            capacity = flash.BootloaderCapacity("/dev/ttyACM1", time.time(), "1.0.0", 1,
                                                512, 0x74, 0x270A0A40, False)
            with mock.patch.object(flash, "probe_bootloader", side_effect=[boot, boot, boot, changed]), \
                 mock.patch.object(flash, "probe_bootloader_capacity", return_value=capacity):
                checked = flash.revalidate_flash_start(plan, "/dev/ttyACM1")
                FakeSession.instances.clear()
                with self.assertRaisesRegex(flash.FlashError, "USB identity changed before"):
                    flash.run_flash(checked.plan, process_factory=FakeSession).start()
            self.assertEqual(FakeSession.instances, [])

    def test_legacy_fullimage_rejects_bootrom_overlap_even_in_hashed_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = legacy_fullimage_bundle(
                updater.extract_bundle(make_bundle(folder), folder / "extracted").path,
                second_address=0x100000)
            device = legacy_evidence(bundle)
            with self.assertRaisesRegex(flash.FlashError, "overlaps bootrom"):
                flash.prepare_flash(bundle.path, "rdv4", device.port, "fullimage", device,
                                    check_access=False)

    def test_v7_probe_fails_closed_on_other_model_or_unverified_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)

            def run(argv, **kwargs):
                return (subprocess.CompletedProcess(argv, 1, "", "Capabilities structure version (v7 != v13)")
                        if Path(argv[0]) == bundle.client.resolve() else
                        subprocess.CompletedProcess(argv, 0, "Firmware.................. PM3 GENERIC", ""))

            with self.assertRaisesRegex(flash.FlashError, "did not identify RDV4"):
                flash.probe_device(bundle.client, "/dev/ttyACM0",
                                   legacy_rdv4_bundle=bundle, runner=run)
            forged = replace(evidence("rdv4", "/dev/ttyACM0"),
                             probe_kind="legacy_rdv4_v7", probe_binary_sha256="0" * 64,
                             legacy_signature_output="Signature............... ( ok )\nGenuine Proxmark3 RDV4 signature detected")
            with self.assertRaisesRegex(flash.FlashError, "not read with this verified bundle"):
                flash.prepare_flash(bundle.path, "rdv4", forged.port, "both", forged,
                                    check_access=False)
            no_legacy = updater.extract_bundle(make_bundle(folder / "other"), folder / "other-extracted")
            with self.assertRaisesRegex(flash.FlashError, "not read with this verified bundle"):
                flash.prepare_flash(no_legacy.path, "rdv4", forged.port, "both", forged,
                                    check_access=False)

    def test_v7_fallback_requires_exact_capabilities_mismatch(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            calls = []

            def run(argv, **kwargs):
                calls.append(argv)
                return subprocess.CompletedProcess(argv, 1, "", "USB timed out")

            with self.assertRaisesRegex(flash.FlashError, "could not complete hw version"):
                flash.probe_device(bundle.client, "/dev/ttyACM0",
                                   legacy_rdv4_bundle=bundle, runner=run)
            self.assertEqual(len(calls), 1)

    def test_tampered_legacy_binary_never_executes(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            bundle.legacy_rdv4_probe.write_bytes(b"changed after validation")
            calls = []

            def run(argv, **kwargs):
                calls.append(tuple(argv))
                return subprocess.CompletedProcess(argv, 1, "", "Capabilities structure version (v7 != v13)")

            with self.assertRaisesRegex(flash.FlashError, "failed verification"):
                flash.probe_device(bundle.client, "/dev/ttyACM0",
                                   legacy_rdv4_bundle=bundle, runner=run)
            self.assertEqual(len(calls), 1)

    def test_legacy_probe_rejects_missing_signature_or_usb_reconnect(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = add_legacy_probe(updater.extract_bundle(make_bundle(folder), folder / "extracted").path)
            modern = subprocess.CompletedProcess([], 1, "", "Capabilities structure version (v7 != v13)")
            version = subprocess.CompletedProcess([], 0,
                "[ Model ] Device.................... RDV4\nFirmware.................. RDV4", "")
            bad_signature = subprocess.CompletedProcess([], 0, "Signature............... ( fail )", "")

            # The two version responses are valid, but no genuine signature is present.
            responses = iter((modern, version, bad_signature))
            with self.assertRaisesRegex(flash.FlashError, "signature could not be verified"):
                flash.probe_device(bundle.client, "/dev/ttyACM0",
                                   legacy_rdv4_bundle=bundle,
                                   runner=lambda argv, **kwargs: next(responses))

            good_signature = subprocess.CompletedProcess([], 0,
                "Signature............... ( ok )\nGenuine Proxmark3 RDV4 signature detected", "")
            responses = iter((modern, version, good_signature))
            identity = SimpleNamespace(product="ProxMark-3", serial="serial-1")
            with mock.patch.object(flash, "probe_usb_identity", return_value=identity), \
                 mock.patch.object(flash, "usb_enumeration_generation",
                                   side_effect=("usb:1", "usb:1", "usb:2")):
                with self.assertRaisesRegex(flash.FlashError, "USB identity changed"):
                    flash.probe_device(bundle.client, "/dev/ttyACM0",
                                       legacy_rdv4_bundle=bundle,
                                       runner=lambda argv, **kwargs: next(responses))

    def test_post_flash_revision_requires_exact_embedded_image_version(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / "fullimage.elf"
            gitversion = "Iceman/HEAD/v4.23346"
            buildtime = "2026-12-13 22:59:11"
            fingerprint = "b541450fc"
            record = (b"PM5V\x01\x01\x02"
                      + gitversion.encode().ljust(50, b"\0")
                      + buildtime.encode().ljust(30, b"\0")
                      + fingerprint.encode().ljust(10, b"\0"))
            image.write_bytes(b"ELF fixture" + record + b"end")
            bundle = updater.BundleInfo("a" * 40, "stable", "v4.23346", root,
                                        {"profiles": {"pm5": {"fullimage": image.name}}})
            expected = f"{gitversion}-suspect {buildtime} {fingerprint}"
            self.assertEqual(flash._embedded_image_version(image, "pm5"), expected)
            self.assertIs(flash._component_revision_match(f"OS......... {expected}",
                                                          bundle, "pm5", "OS"), True)
            different = expected.replace(fingerprint, "deadbeef0")
            self.assertIs(flash._component_revision_match(f"OS......... {different}",
                                                          bundle, "pm5", "OS"), False)
            image.write_bytes(b"no embedded version")
            self.assertIsNone(flash._component_revision_match(f"OS......... {expected}",
                                                               bundle, "pm5", "OS"))

    def test_usb_reenumeration_generation_and_confirmation(self):
        with tempfile.TemporaryDirectory() as temp:
            sysfs = Path(temp)
            device = sysfs / "class/tty/ttyACM0/device"
            device.mkdir(parents=True)
            for name, value in {"idVendor": "9ac4", "idProduct": "4b8f",
                                "busnum": "1", "devnum": "5"}.items():
                (device / name).write_text(value, encoding="ascii")
            first = flash.usb_enumeration_generation("/dev/ttyACM0", sysfs)
            self.assertIsNotNone(first)
            (device / "devnum").write_text("6", encoding="ascii")
            second = flash.usb_enumeration_generation("/dev/ttyACM0", sysfs)
            self.assertNotEqual(first, second)
            identity = flash.BootloaderEvidence("/dev/ttyACM0", time.time(),
                                                "proxmark5", "serial-1", "PM5", second)
            self.assertFalse(flash.requires_same_device_confirmation(first, identity))
            self.assertTrue(flash.requires_same_device_confirmation(None, identity))
            with self.assertRaisesRegex(flash.FlashError, "enumeration has not changed"):
                flash.requires_same_device_confirmation(second, identity)

    def test_pm5_fpga_status_distinguishes_match_mismatch_and_unknown(self):
        self.assertIs(flash._pm5_fpga_match("  Usercode... 0x0000817E ( ok )"), True)
        self.assertIs(flash._pm5_fpga_match("    FPGA...... usercode 0x0000817E ( ok )"), True)
        self.assertIs(flash._pm5_fpga_match("  Usercode... 0x0000817E ( outdated )"), False)
        self.assertIs(flash._pm5_fpga_match("    FPGA...... usercode 0x0000817E ( outdated )"), False)
        self.assertIsNone(flash._pm5_fpga_match("  Usercode... unknown ( n/a )"))
        self.assertIsNone(flash._pm5_fpga_match("  OS......... built"))

    def test_bwm_post_upgrade_version_matches_image_or_git_suffix(self):
        with tempfile.TemporaryDirectory() as temp:
            image = Path(temp) / "bwm.bin"
            header = bytearray(0x50)
            header[0] = 0xE9
            header[0x0C:0x0E] = (0x000C).to_bytes(2, "little")
            header[0x20:0x24] = (0xABCD5432).to_bytes(4, "little")
            header[0x30:0x30 + len(b"V10-12-gdeadbeef")] = b"V10-12-gdeadbeef"
            image.write_bytes(header)
            prefix = "[#] Battery\n[#]   Charge.............. 83 %\n[#] BWM\n"
            for running in ("V10-12-gdeadbeef", "deadbeef"):
                with self.subTest(running=running):
                    status = prefix + f"[#]   Firmware............ {running} on ESP32-C2\n[#] Power\n"
                    self.assertIs(flash._bwm_revision_match(image, status), True)
            mismatch = prefix + "[#]   Firmware............ V9 on ESP32-C2\n[#] Power\n"
            self.assertIs(flash._bwm_revision_match(image, mismatch), False)
            unknown = prefix + "[#]   Firmware............ unknown, link 1.5 Mbps\n[#] Power\n"
            self.assertIsNone(flash._bwm_revision_match(image, unknown))
            self.assertIsNone(flash._bwm_revision_match(image, "[#] Firmware............ V10\n"))

    def test_live_version_parser_recognizes_three_profiles(self):
        cases = {
            "Firmware.................. PM3 RDV4": "rdv4",
            "Firmware.................. RDV4": "rdv4",
            "Firmware.................. PM3 GENERIC": "pm3generic",
            "Firmware.................. GENERIC": "pm3generic",
            "Firmware.................. PM5": "pm5",
        }
        for output, model in cases.items():
            with self.subTest(model=model):
                self.assertEqual(flash.parse_version_output(output, "/dev/ttyACM0").model, model)
        with self.assertRaisesRegex(flash.FlashError, "exactly one"):
            flash.parse_version_output("Firmware.................. unknown", "/dev/ttyACM0")

    def test_pm5_chip_uid_is_exactly_one_nonzero_96_bit_value(self):
        stem = "Firmware.................. PM5\n"
        line = "[#]   --= Processor Unique ID: 0x00112233445566778899aabb\n"
        self.assertEqual(flash.parse_version_output(stem + line, "ble:AA:BB:CC:DD:EE:FF")
                         .processor_uid, "00112233445566778899AABB")
        for suffix in ("", "[#]   --= Processor Unique ID: 0x0\n",
                       "[#]   --= Processor Unique ID: 0x" + "0" * 24 + "\n",
                       line + line):
            with self.subTest(suffix=suffix):
                self.assertIsNone(flash.parse_version_output(stem + suffix, "/dev/ttyACM0")
                                  .processor_uid)

    def test_bluetooth_serial_is_never_treated_as_usb(self):
        self.assertEqual(flash._transport("/dev/rfcomm0"), "bt")
        with self.assertRaisesRegex(flash.FlashError, "requires USB"):
            flash.prepare_flash(Path("missing"), "rdv4", "/dev/rfcomm0", "fullimage",
                                evidence("rdv4", "/dev/rfcomm0"), check_access=False)
        with self.assertRaisesRegex(flash.FlashError, "use USB"):
            flash.probe_bootloader("/dev/rfcomm0")

    def test_wireless_policy_and_stale_evidence(self):
        port = "ble:AA:BB:CC:DD:EE:FF"
        with self.assertRaisesRegex(flash.FlashError, "first PM5"):
            flash.prepare_flash(Path("missing"), "pm5", port, "fullimage",
                                evidence("pm5", port), first_flash=True, check_access=False)
        with self.assertRaisesRegex(flash.FlashError, "Bootrom flashing requires USB"):
            flash.prepare_flash(Path("missing"), "pm5", port, "bootrom",
                                evidence("pm5", port), check_access=False)
        old = flash.DeviceEvidence("pm5", port, time.time() - 1000, "Firmware... PM5")
        with self.assertRaisesRegex(flash.FlashError, "stale"):
            flash.prepare_flash(Path("missing"), "pm5", port, "fullimage", old, check_access=False)
        missing_uid = replace(evidence("pm5", port), processor_uid=None)
        with self.assertRaisesRegex(flash.FlashError, "Processor Unique ID"):
            flash.prepare_flash(Path("missing"), "pm5", port, "fullimage",
                                missing_uid, check_access=False)

    def test_post_flash_verification_rejects_a_different_wireless_endpoint(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            cases = (
                ("ble:AA:BB:CC:DD:EE:FF", "ble:AA:BB:CC:DD:EE:00"),
                ("tcp:pm5.local:18888", "tcp:other-pm5.local:18888"),
                ("/dev/ttyACM0", "ble:AA:BB:CC:DD:EE:FF"),
            )
            for original, reconnected in cases:
                with self.subTest(original=original, reconnected=reconnected):
                    plan = flash.prepare_flash(bundle.path, "pm5", original, "fullimage",
                                               evidence("pm5", original), check_access=False)
                    job = flash.run_flash(plan, process_factory=FakeSession)
                    job.state = "awaiting_verification"
                    with self.assertRaisesRegex(flash.FlashError, "same endpoint"):
                        job.verify_after_reconnect(
                            reconnected,
                            runner=mock.Mock(side_effect=AssertionError("must not probe a different device")))
                    self.assertEqual(job.state, "awaiting_verification")

    def test_matching_bundle_builds_exact_upstream_flash_argv(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            archive = make_bundle(folder)
            bundle = updater.extract_bundle(archive, folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            self.assertEqual(plan.steps[0].argv, (
                str(bundle.client), "--port", port, "--flash", "--no-bwm", "--image",
                str(bundle.path / "pm0-firmware/pm5/fullimage.elf")))
            self.assertTrue(any("separate BWM action" in line for line in plan.instructions))
            self.assertTrue(any("first bootrom and fullimage flash over USB" in line for line in plan.instructions))
            with mock.patch.object(flash, "_preflight_port"):
                usb_plan = flash.prepare_flash(bundle.path, "rdv4", "/dev/ttyACM0", "both",
                                               evidence("rdv4", "/dev/ttyACM0"), check_access=False)
            self.assertIn("--unlock-bootloader", usb_plan.steps[0].argv)
            self.assertNotIn("--unlock-bootloader", usb_plan.steps[1].argv)

    def test_stable_pm5_flash_omits_unsupported_flag_and_rejects_missing_bwm(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = stable_bundle(Path(temp))
            port = "/dev/ttyACM0"
            device = evidence("pm5", port)
            plan = flash.prepare_flash(bundle.path, "pm5", port, "both", device,
                                       first_flash=True, check_access=False)
            self.assertNotIn("--no-bwm", plan.steps[1].argv)
            self.assertEqual(plan.steps[1].argv[-2], "--image")
            self.assertTrue(any("selected bundle has no BWM image" in line
                                and "master bundle" in line for line in plan.instructions))
            self.assertFalse(any("run the separate BWM upgrade" in line
                                 for line in plan.instructions))
            status = flash.BwmStatus(port, time.time(), 67, "Charge.................. 67 %")
            with self.assertRaisesRegex(flash.FlashError, "no BWM firmware image"):
                flash.prepare_bwm_upgrade(bundle.path, port, device, status, check_access=False)

    def test_pm5_bootrom_requires_a_matching_recovery_image(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            make_bundle(folder)
            root = folder / "payload"
            manifest_path = root / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            recovery = manifest["profiles"]["pm5"].pop("recovery")
            manifest["features"].pop("pm5_recovery_image")
            del manifest["files"][recovery]
            (root / recovery).unlink()
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(flash.FlashError, "matching verified DFU recovery image"):
                flash.prepare_flash(root, "pm5", "/dev/ttyACM0", "both",
                                    evidence("pm5", "/dev/ttyACM0"), check_access=False)

    def test_stable_pm5_verification_proves_core_but_leaves_fpga_unproved(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = stable_bundle(Path(temp))
            port = "/dev/ttyACM0"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "both",
                                       evidence("pm5", port), first_flash=True,
                                       check_access=False)
            job = flash.run_flash(plan, process_factory=FakeSession)
            job.state = "awaiting_verification"
            version = "Iceman/HEAD/v4.23346 2026-12-13 22:59:11 b541450fc"

            def live_runner(argv, **kwargs):
                output = ("Firmware.................. PM5\n"
                          f"Bootrom.... {version}\n"
                          f"OS......... {version}\n"
                          "  Usercode... 0x0000817E ( ok )\n") if argv[-1] == "hw version" else "[#] Memory\n"
                return subprocess.CompletedProcess(argv, 0, output, "")

            with mock.patch.object(flash, "_embedded_image_version", return_value=version):
                result = job.verify_after_reconnect(port, confirmed_same_device=True,
                                                    runner=live_runner)
            self.assertIs(result.bootrom_match, True)
            self.assertIs(result.os_match, True)
            self.assertIs(result.revision_match, True)
            self.assertIsNone(result.fpga_match)
            self.assertIsNone(result.bwm_match)
            self.assertFalse(result.complete)
            self.assertEqual(job.state, "verification_incomplete")

    def test_two_step_job_pauses_for_verified_bootloader_reconnect(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "/dev/ttyACM0"
            first = flash.DeviceEvidence("pm5", port, time.time() - 1,
                                         "Firmware.................. PM5", "Proxmark5", "serial-1", "usb:1")
            plan = flash.prepare_flash(bundle.path, "pm5", port, "both", first,
                                       first_flash=True, check_access=False)
            plan = replace(plan, usb_generation="usb:2")
            self.assertTrue(any("reinstall the BWM" in line for line in plan.instructions))
            self.assertIn("--no-bwm", plan.steps[1].argv)
            FakeSession.instances.clear()
            job = flash.run_flash(plan, process_factory=FakeSession)
            self.assertEqual(job.state, "ready")
            job.start()
            self.assertEqual(job.state, "running")
            FakeSession.instances[0].events = [TerminalEvent("output", "flashing"), TerminalEvent("exit", returncode=0)]
            events = job.poll()
            self.assertEqual([e.kind for e in events], ["output", "awaiting_reconnect"])
            self.assertIn("charging above 50%", events[-1].text)
            with self.assertRaisesRegex(flash.FlashError, "must follow the completed flash step"):
                job.continue_after_reconnect(bootloader=flash.BootloaderEvidence(
                    port, job.last_step_finished_at - 1, "Proxmark5", "serial-1", "PM5", "usb:3"))
            with self.assertRaisesRegex(flash.FlashError, "enumeration has not changed"):
                job.continue_after_reconnect(bootloader=flash.BootloaderEvidence(
                    port, time.time(), "Proxmark5", "serial-1", "PM5", "usb:2"))
            with self.assertRaisesRegex(flash.FlashError, "differs"):
                job.continue_after_reconnect(bootloader=flash.BootloaderEvidence(
                    port, time.time(), "Proxmark5", "serial-2", "PM5", "usb:3"))
            new_port = "/dev/ttyACM1"
            with mock.patch.object(flash, "_preflight_port"):
                job.continue_after_reconnect(bootloader=flash.BootloaderEvidence(
                    new_port, time.time(), "Proxmark5", "serial-1", "PM5", "usb:3"))
            self.assertEqual(job.state, "running")
            self.assertEqual(FakeSession.instances[1].argv[2], new_port)
            FakeSession.instances[1].events = [TerminalEvent("exit", returncode=0)]
            self.assertEqual(job.poll()[0].kind, "awaiting_verification")
            self.assertEqual(job.state, "awaiting_verification")

            def live_runner(argv, **kwargs):
                version = "Iceman/HEAD/v4.test-suspect 2026-12-13 22:59:11 b541450fc"
                output = ("Firmware.................. PM5\n"
                          f"Bootrom.... {version}\n"
                          f"OS......... {version}\n"
                          "  Usercode... 0x0000817E ( ok )\n") if argv[-1] == "hw version" else "[#] Memory\n[#] Available memory........ 1000\n"
                return subprocess.CompletedProcess(argv, 0, output, "")

            with mock.patch.object(flash, "_bwm_revision_match", return_value=True), \
                    mock.patch.object(flash, "_embedded_image_version",
                                      return_value="Iceman/HEAD/v4.test-suspect 2026-12-13 22:59:11 b541450fc"):
                result = job.verify_after_reconnect(new_port, confirmed_same_device=True, runner=live_runner)
            self.assertTrue(result.revision_match)
            self.assertTrue(result.bootrom_match)
            self.assertTrue(result.os_match)
            self.assertTrue(result.fpga_match)
            self.assertTrue(result.bwm_match)
            self.assertTrue(result.bwm_deferred)
            self.assertTrue(result.complete)
            self.assertEqual(job.state, "verified")

    def test_pm5_fullimage_with_missing_bwm_is_incomplete_even_if_os_and_fpga_match(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            job = flash.run_flash(plan, process_factory=FakeSession)
            job.state = "awaiting_verification"

            def live_runner(argv, **kwargs):
                output = ("Firmware.................. PM5\n"
                          "OS......... Iceman/HEAD/v4.test-suspect 2026-12-13 22:59:11 b541450fc\n"
                          "  --= Processor Unique ID: 0x00112233445566778899AABB\n"
                          "  Usercode... 0x0000817E ( ok )\n") if argv[-1] == "hw version" else "[#] Memory\n"
                return subprocess.CompletedProcess(argv, 0, output, "")

            with mock.patch.object(flash, "_embedded_image_version",
                                   return_value="Iceman/HEAD/v4.test-suspect 2026-12-13 22:59:11 b541450fc"):
                result = job.verify_after_reconnect(port, runner=live_runner)
            self.assertTrue(result.os_match)
            self.assertTrue(result.fpga_match)
            self.assertIsNone(result.bwm_match)
            self.assertFalse(result.complete)
            self.assertEqual(job.state, "verification_incomplete")

    def test_wireless_pm5_verification_rejects_a_different_chip_uid(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            job = flash.run_flash(plan, process_factory=FakeSession)
            job.state = "awaiting_verification"

            def live_runner(argv, **kwargs):
                return subprocess.CompletedProcess(
                    argv, 0,
                    "Firmware.................. PM5\n"
                    "  --= Processor Unique ID: 0xFFEEDDCCBBAA998877665544\n", "")

            with self.assertRaisesRegex(flash.FlashError, "Processor Unique ID changed"):
                job.verify_after_reconnect(port, runner=live_runner)
            self.assertEqual(job.state, "awaiting_verification")

    def test_final_start_check_accepts_reenumerated_matching_bootloader(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            original = flash.DeviceEvidence("pm5", "/dev/ttyACM0", time.time() - 2,
                                            "Firmware.................. PM5", "Proxmark5", "serial-1", "usb:1")
            plan = flash.prepare_flash(bundle.path, "pm5", original.port, "both", original,
                                       first_flash=True, check_access=False)
            newer = flash.BootloaderEvidence("/dev/ttyACM1", time.time(), "Proxmark5 Bootloader",
                                              "serial-1", "PM5", "usb:2")
            with mock.patch.object(flash, "probe_bootloader", return_value=newer):
                checked = flash.revalidate_flash_start(plan, newer.port)
            self.assertFalse(checked.needs_same_device_confirmation)
            self.assertEqual(checked.plan.port, newer.port)
            job = flash.run_flash(checked.plan, process_factory=FakeSession)
            job.start()
            self.assertEqual(FakeSession.instances[-1].argv[2], newer.port)
            job.close()

            with mock.patch.object(flash, "probe_bootloader", return_value=flash.BootloaderEvidence(
                    newer.port, time.time(), newer.product, "another-serial", "PM5")):
                with self.assertRaisesRegex(flash.FlashError, "USB serial changed"):
                    flash.revalidate_flash_start(plan, newer.port)
            with mock.patch.object(flash, "probe_bootloader", return_value=newer):
                with self.assertRaisesRegex(flash.FlashError, "stale"):
                    flash.revalidate_flash_start(plan, newer.port, now=original.observed_at + 301)

    def test_final_start_check_reprobes_device_and_bundle(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            refreshed = evidence("pm5", port)
            with mock.patch.object(flash, "probe_device", return_value=refreshed) as probe:
                checked = flash.revalidate_flash_start(plan)
            probe.assert_called_once_with(bundle.client, port)
            self.assertEqual(checked.plan.evidence, refreshed)
            self.assertFalse(checked.needs_same_device_confirmation)
            for changed in (None, "FFEEDDCCBBAA998877665544"):
                with self.subTest(changed_uid=changed), \
                     mock.patch.object(flash, "probe_device", return_value=replace(
                         refreshed, processor_uid=changed)):
                    with self.assertRaisesRegex(flash.FlashError, "Processor Unique ID changed"):
                        flash.revalidate_flash_start(plan)
            (bundle.path / "pm0-firmware/pm5/fullimage.elf").write_bytes(b"changed")
            with self.assertRaisesRegex(flash.FlashError, "Firmware bundle changed"):
                flash.revalidate_flash_start(plan)

    def test_same_sha_bundle_replacement_is_rejected_before_first_write(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            replace_same_sha_fullimage(bundle.path)
            with self.assertRaisesRegex(flash.FlashError, "Firmware bundle changed"):
                flash.revalidate_flash_start(plan)
            FakeSession.instances.clear()
            job = flash.run_flash(plan, process_factory=FakeSession)
            with self.assertRaisesRegex(flash.FlashError, "Firmware bundle changed"):
                job.start()
            self.assertFalse(FakeSession.instances)

    def test_same_sha_bundle_replacement_is_rejected_before_second_write(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "/dev/ttyACM0"
            first = flash.DeviceEvidence("pm5", port, time.time() - 1,
                                         "Firmware.................. PM5", "Proxmark5", "serial-1", "usb:1")
            plan = flash.prepare_flash(bundle.path, "pm5", port, "both", first,
                                       first_flash=True, check_access=False)
            plan = replace(plan, usb_generation="usb:2")
            FakeSession.instances.clear()
            job = flash.run_flash(plan, process_factory=FakeSession)
            job.start()
            FakeSession.instances[0].events = [TerminalEvent("exit", returncode=0)]
            self.assertEqual(job.poll()[0].kind, "awaiting_reconnect")
            replace_same_sha_fullimage(bundle.path)
            bootloader = flash.BootloaderEvidence(port, time.time() + 1,
                                                  "Proxmark5", "serial-1", "PM5", "usb:3")
            with mock.patch.object(flash, "_preflight_port"):
                with self.assertRaisesRegex(flash.FlashError, "Firmware bundle changed"):
                    job.continue_after_reconnect(bootloader=bootloader)
            self.assertEqual(len(FakeSession.instances), 1)
            self.assertEqual(job.state, "awaiting_reconnect")

    def test_changed_flash_flags_are_rejected_before_write(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                       evidence("pm5", port), check_access=False)
            step = plan.steps[0]
            changed = replace(step, argv=tuple(arg for arg in step.argv if arg != "--no-bwm"))
            plan = replace(plan, steps=(changed,))
            FakeSession.instances.clear()
            with self.assertRaisesRegex(flash.FlashError, "flash arguments changed"):
                flash.run_flash(plan, process_factory=FakeSession).start()
            self.assertFalse(FakeSession.instances)

    def test_bwm_upgrade_uses_same_bundle_and_requires_live_battery(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            device = evidence("pm5", port)
            status = flash.BwmStatus(port, time.time(), 67, "Charge.................. 67 %")
            plan = flash.prepare_bwm_upgrade(bundle.path, port, device, status, check_access=False)
            self.assertEqual(plan.mode, "bwm")
            self.assertEqual(plan.steps[0].argv[-1],
                             "pm5 bwm upgrade -f client/resources/proxmark5_ble_wifi_module.bin")
            low = flash.BwmStatus(port, time.time(), 49, "Charge.................. 49 %")
            with self.assertRaisesRegex(flash.FlashError, "at least 50%"):
                flash.prepare_bwm_upgrade(bundle.path, port, device, low, check_access=False)
            with self.assertRaisesRegex(flash.FlashError, "Processor Unique ID"):
                flash.prepare_bwm_upgrade(bundle.path, port,
                                          replace(device, processor_uid=None), status,
                                          check_access=False)

    def test_bwm_unconfirmed_final_reply_requires_version_check_before_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            bundle = updater.extract_bundle(make_bundle(folder), folder / "extracted")
            port = "ble:AA:BB:CC:DD:EE:FF"
            status = flash.BwmStatus(port, time.time(), 67, "Charge.................. 67 %")
            plan = flash.prepare_bwm_upgrade(bundle.path, port, evidence("pm5", port),
                                             status, check_access=False)
            FakeSession.instances.clear()
            job = flash.run_flash(plan, process_factory=FakeSession)
            job.start()
            FakeSession.instances[-1].events = [
                TerminalEvent("output", "[!] No confirmation from BWM after the upl"),
                TerminalEvent("output", "oad. The update result is unknown.\n[=] PM5 reset requested\n"),
                TerminalEvent("exit", returncode=5),
            ]
            events = job.poll()
            self.assertEqual([event.kind for event in events],
                             ["output", "output", "awaiting_verification_unknown"])
            self.assertEqual(events[-1].returncode, 5)
            self.assertIn("before retrying", events[-1].text)
            self.assertEqual(job.state, "awaiting_verification")

            def live_runner(argv, **kwargs):
                output = ("Firmware.................. PM5\n"
                          "  --= Processor Unique ID: 0x00112233445566778899AABB\n"
                          if argv[-1] == "hw version"
                          else "[#] BWM\n[#]   Firmware............ V1 on ESP32-C2\n")
                return subprocess.CompletedProcess(argv, 0, output, "")

            with mock.patch.object(flash, "_bwm_revision_match", return_value=True):
                result = job.verify_after_reconnect(port, runner=live_runner)
            self.assertTrue(result.complete)
            self.assertEqual(job.state, "verified")

            failed = flash.run_flash(plan, process_factory=FakeSession)
            failed.start()
            FakeSession.instances[-1].events = [
                TerminalEvent("output", "BWM firmware update could not be confirmed after 6 attempts\n"),
                TerminalEvent("exit", returncode=5),
            ]
            self.assertEqual(failed.poll()[-1].kind, "failure")
            self.assertEqual(failed.state, "failed")

            core_plan = flash.prepare_flash(bundle.path, "pm5", port, "fullimage",
                                            evidence("pm5", port), check_access=False)
            core = flash.run_flash(core_plan, process_factory=FakeSession)
            core.start()
            FakeSession.instances[-1].events = [
                TerminalEvent("output", flash._BWM_UNKNOWN_RESULT),
                TerminalEvent("exit", returncode=5),
            ]
            self.assertEqual(core.poll()[-1].kind, "failure")
            self.assertEqual(core.state, "failed")


if __name__ == "__main__":
    unittest.main()
