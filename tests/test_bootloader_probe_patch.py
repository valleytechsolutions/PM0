"""The checked upstream adaptation never reaches a flash or reset command."""

from pathlib import Path
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch

from patches import apply_bootloader_probe as probe
from pm0 import updater
from tests.test_updater import make_bundle


class BootloaderProbePatchTests(unittest.TestCase):
    def test_probe_protocol_is_read_only_and_requires_raw_evidence(self):
        body = probe.PROBE_FUNCTION
        sent = [line.strip() for line in body.splitlines() if "SendCommandBL(" in line]
        self.assertEqual(sent, [
            "SendCommandBL(CMD_DEVICE_INFO, 0, 0, 0, NULL, 0);",
            "SendCommandBL(CMD_CHIP_TYPE, 0, 0, 0, NULL, 0);",
            "SendCommandBL(CMD_CHIP_INFO, 0, 0, 0, NULL, 0);",
            "SendCommandBL(CMD_BL_VERSION, 0, 0, 0, NULL, 0);",
            "SendCommandBL(CMD_DEVICE_INFO, 0, 0, 0, NULL, 0);",
        ])
        for unsafe in ("CMD_START_FLASH", "CMD_HARDWARE_RESET", "flash_start_flashing(",
                       "flash_reboot_bootloader(", "CMD_FINISH_WRITE", "CMD_WRITE_MEM"):
            self.assertNotIn(unsafe, body)
        for required in ("DEVICE_INFO_FLAG_CURRENT_MODE_BOOTROM",
                         "DEVICE_INFO_FLAG_CURRENT_MODE_OS", "DEVICE_INFO_FLAG_UNDERSTANDS_CHIP_TYPE",
                         "resp.cmd != CMD_DEVICE_INFO", "resp.cmd != CMD_CHIP_TYPE",
                         "resp.cmd != CMD_CHIP_INFO", "resp.cmd != CMD_BL_VERSION",
                         "chiptype != MAIN_CHIP_TYPE_AT91", "((chipinfo & 0xF00) >> 8) != 10",
                         "BL_VERSION_MAJOR(version) < BL_VERSION_FIRST_MAJOR",
                         "chiptype_observed ? \"0\" : \"unknown\"",
                         "PM0_BOOTLOADER_PROBE mode=bootrom"):
            self.assertIn(required, body)
        required_flags = body.split("const uint32_t required =", 1)[1].split(";", 1)[0]
        self.assertNotIn("DEVICE_INFO_FLAG_UNDERSTANDS_CHIP_TYPE", required_flags)

    def test_unknown_source_fails_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / probe.SOURCE
            path.parent.mkdir(parents=True)
            path.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "Unreviewed upstream"):
                probe.apply(Path(folder))
            self.assertEqual(path.read_text(encoding="utf-8"), "int main(void) { return 0; }\n")

    def test_unique_anchors_and_probe_mode_precede_flash_mode(self):
        original = (
            "static int dumpmem_pm3(\n"
            '        PrintAndLogEx(NORMAL, "      --dumpmem <dumpfile>                dumps Proxmark3 flash memory to file");\n'
            "    bool dumpmem_mode = false;\n"
            '        if (strcmp(argv[i], "--dumpmem") == 0) {\n'
            "    if (dumpmem_mode) {\n        int ret = 1;\n"
            "    if (flash_mode) {\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / probe.SOURCE
            path.parent.mkdir(parents=True)
            path.write_text(original, encoding="utf-8")
            from hashlib import sha256
            with patch.object(probe, "REVIEWED_SHA256", {sha256(path.read_bytes()).hexdigest()}):
                probe.apply(Path(folder))
            changed = path.read_text(encoding="utf-8")
            self.assertLess(changed.index("if (pm0_bootloader_probe_mode) {"),
                            changed.index("if (flash_mode) {"))
            self.assertIn("exit((ret == PM3_SUCCESS) ? EXIT_SUCCESS : EXIT_FAILURE);", changed)

    def test_manifest_capability_requires_hashed_patch_source(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            make_bundle(root)
            payload = root / "payload"
            manifest_path = payload / updater.MANIFEST
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            source = payload / updater.BOOTLOADER_PROBE_SOURCE
            source.write_text(probe.PROBE_FUNCTION, encoding="utf-8")
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            manifest["files"][updater.BOOTLOADER_PROBE_SOURCE] = digest
            manifest["features"]["rdv4_bootloader_probe"] = True
            manifest["adaptations"]["rdv4_bootloader_probe"] = {
                "path": updater.BOOTLOADER_PROBE_SOURCE,
                "sha256": digest,
                "source": "PM0 patches/apply_bootloader_probe.py",
            }
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            updater.load_manifest(payload, verify_files=True)
            source.write_text("unreviewed source\n", encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "source differs"):
                updater.load_manifest(payload)
            source.write_text(probe.PROBE_FUNCTION, encoding="utf-8")
            manifest["features"].pop("rdv4_bootloader_probe")
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            with self.assertRaisesRegex(updater.BundleError, "feature disagrees"):
                updater.load_manifest(payload)


if __name__ == "__main__":
    unittest.main()
