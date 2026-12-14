#!/usr/bin/env python3
"""Add PM0's reviewed, read-only RDV4 bootloader capability probe.

The probe is deliberately separate from upstream's flasher. It requires a
manually entered bootrom and only sends DEVICE_INFO, CHIP_TYPE, CHIP_INFO and
BL_VERSION. Source changes must be reviewed before accepting a new upstream
revision; an unknown proxmark3.c is never silently patched.
"""

from hashlib import sha256
from pathlib import Path
import sys


SOURCE = Path("client/src/proxmark3.c")
REVIEWED_SHA256 = {
    # RRG master 7c53d465498beaead1ce0bf901bb8d2ae577e29e
    "149f9eecb0884a11617987df6f4a7751046edbe5e21ac38e69b856f735b05f59",
    # RRG v4.23346 dc0110c29d320e04b37ea436ee2924901407ae72
    "7141dcecd89fd13bd506baad825991f7f779468042ac3ae9e82c4efa1c7e971e",
}
MARKER = "PM0_BOOTLOADER_PROBE"

PROBE_FUNCTION = '''// PM0: read-only capability check for a manually entered RDV4 bootrom.
// No flash/reboot/reset path is called here. See patches/apply_bootloader_probe.py.
static int pm0_bootloader_probe(const char *serial_port_name) {
    const uint32_t required = DEVICE_INFO_FLAG_CURRENT_MODE_BOOTROM |
                              DEVICE_INFO_FLAG_UNDERSTANDS_START_FLASH |
                              DEVICE_INFO_FLAG_UNDERSTANDS_CHIP_INFO |
                              DEVICE_INFO_FLAG_UNDERSTANDS_VERSION;
    PacketResponseNG resp;
    uint32_t flags = 0;
    uint32_t chiptype = 0;
    bool chiptype_observed = false;
    uint32_t chipinfo = 0;
    uint32_t version = 0;
    int ret = PM3_EUNDEF;

    // Bootloader flashing is USB-only. Do not probe a wireless serial bridge.
    if (serial_port_name == NULL ||
            (strncmp(serial_port_name, "/dev/ttyACM", 11) != 0 &&
             strncmp(serial_port_name, "/dev/serial/by-id/", 18) != 0)) {
        PrintAndLogEx(ERR, "PM0 bootloader probe requires an explicit USB CDC port");
        return PM3_EINVARG;
    }
    if (!OpenProxmark(&g_session.current_device, serial_port_name, true, 60, true, FLASHMODE_SPEED)) {
        PrintAndLogEx(ERR, "PM0 bootloader probe could not open %s", serial_port_name);
        return PM3_ETIMEOUT;
    }

    clearCommandBuffer();
    SendCommandBL(CMD_DEVICE_INFO, 0, 0, 0, NULL, 0);
    if (!WaitForResponseTimeout(CMD_DEVICE_INFO, &resp, 8000) || resp.cmd != CMD_DEVICE_INFO) {
        PrintAndLogEx(ERR, "PM0 bootloader probe: no valid device-info reply");
        goto finish;
    }
    flags = (uint32_t)resp.oldarg[0];
    if ((flags & required) != required || (flags & DEVICE_INFO_FLAG_CURRENT_MODE_OS) != 0) {
        PrintAndLogEx(ERR, "PM0 bootloader probe: manually enter a compatible bootrom first (flags=0x%08x)", flags);
        goto finish;
    }

    // Older RDV4 bootroms have no CHIP_TYPE command. Treat that as unreported,
    // never as an observed AT91 response; the raw AT91 CIDR is still required.
    if ((flags & DEVICE_INFO_FLAG_UNDERSTANDS_CHIP_TYPE) != 0) {
        clearCommandBuffer();
        SendCommandBL(CMD_CHIP_TYPE, 0, 0, 0, NULL, 0);
        if (!WaitForResponseTimeout(CMD_CHIP_TYPE, &resp, 8000) || resp.cmd != CMD_CHIP_TYPE) {
            PrintAndLogEx(ERR, "PM0 bootloader probe: no valid chip-type reply");
            goto finish;
        }
        chiptype = (uint32_t)resp.oldarg[0];
        chiptype_observed = true;
        if (chiptype != MAIN_CHIP_TYPE_AT91) {
            PrintAndLogEx(ERR, "PM0 bootloader probe: device is not AT91 (type=%u)", chiptype);
            goto finish;
        }
    }

    clearCommandBuffer();
    SendCommandBL(CMD_CHIP_INFO, 0, 0, 0, NULL, 0);
    if (!WaitForResponseTimeout(CMD_CHIP_INFO, &resp, 8000) || resp.cmd != CMD_CHIP_INFO) {
        PrintAndLogEx(ERR, "PM0 bootloader probe: no valid chip-info reply");
        goto finish;
    }
    chipinfo = (uint32_t)resp.oldarg[0];
    // AT91 CHIPID NVPSIZ code 10 means exactly 512 KiB; see upstream flash.c.
    if (((chipinfo & 0xF00) >> 8) != 10) {
        PrintAndLogEx(ERR, "PM0 bootloader probe: chip is not 512 KiB (chipinfo=0x%08x)", chipinfo);
        goto finish;
    }

    clearCommandBuffer();
    SendCommandBL(CMD_BL_VERSION, 0, 0, 0, NULL, 0);
    if (!WaitForResponseTimeout(CMD_BL_VERSION, &resp, 8000) || resp.cmd != CMD_BL_VERSION) {
        PrintAndLogEx(ERR, "PM0 bootloader probe: no valid bootloader-version reply");
        goto finish;
    }
    version = (uint32_t)resp.oldarg[0];
    if (BL_VERSION_MAJOR(version) < BL_VERSION_FIRST_MAJOR ||
            BL_VERSION_MAJOR(version) > BL_VERSION_LAST_MAJOR) {
        PrintAndLogEx(ERR, "PM0 bootloader probe: unsupported version 0x%08x", version);
        goto finish;
    }

    printf("PM0_BOOTLOADER_PROBE mode=bootrom flags=0x%08x chiptype=%s chiptype_observed=%u chipinfo=0x%08x flash_kib=512 bl_version=%u.%u.%u bl_major=%u supports_512k=1\\n",
           flags, chiptype_observed ? "0" : "unknown", chiptype_observed ? 1u : 0u,
           chipinfo, BL_VERSION_MAJOR(version), BL_VERSION_MINOR(version),
           BL_VERSION_PATCH(version), BL_VERSION_MAJOR(version));
    fflush(stdout);
    ret = PM3_SUCCESS;

finish:
    clearCommandBuffer();
    // Match upstream dumpmem's bootrom close path without resetting the device.
    g_session.current_device->g_conn->run = false;
    SendCommandBL(CMD_DEVICE_INFO, 0, 0, 0, NULL, 0);
    CloseProxmark(g_session.current_device);
    return ret;
}

'''


def _replace_one(source: str, before: str, after: str) -> str:
    if source.count(before) != 1:
        raise RuntimeError(f"Upstream proxmark3.c anchor changed: {before[:70]!r}")
    return source.replace(before, after, 1)


def apply(source_root: Path) -> Path:
    path = Path(source_root) / SOURCE
    original_bytes = path.read_bytes()
    if sha256(original_bytes).hexdigest() not in REVIEWED_SHA256:
        raise RuntimeError("Unreviewed upstream proxmark3.c; review the read-only probe before building")
    source = original_bytes.decode("utf-8").replace("\r\n", "\n")
    source = _replace_one(source, "static int dumpmem_pm3(", PROBE_FUNCTION + "static int dumpmem_pm3(")
    source = _replace_one(source,
                          '        PrintAndLogEx(NORMAL, "      --dumpmem <dumpfile>                dumps Proxmark3 flash memory to file");',
                          '        PrintAndLogEx(NORMAL, "      --bootloader-version               PM0 read-only RDV4 bootrom capability check (USB)");\n'
                          '        PrintAndLogEx(NORMAL, "      --dumpmem <dumpfile>                dumps Proxmark3 flash memory to file");')
    source = _replace_one(source, "    bool dumpmem_mode = false;",
                          "    bool pm0_bootloader_probe_mode = false;\n    bool dumpmem_mode = false;")
    source = _replace_one(source, '        if (strcmp(argv[i], "--dumpmem") == 0) {',
                          '        if (strcmp(argv[i], "--bootloader-version") == 0) {\n'
                          '            pm0_bootloader_probe_mode = true;\n'
                          '            continue;\n'
                          '        }\n'
                          '        if (strcmp(argv[i], "--dumpmem") == 0) {')
    source = _replace_one(source, "    if (dumpmem_mode) {\n        ",
                          "    if (pm0_bootloader_probe_mode) {\n"
                          "        if (flash_mode || reboot_bootloader_mode || dumpmem_mode || flash_can_write_bl ||\n"
                          "                flash_num_files || script_cmd || script_cmds_file || stayInCommandLoop) {\n"
                          "            PrintAndLogEx(ERR, \"PM0 bootloader probe cannot be combined with another mode\");\n"
                          "            exit(EXIT_FAILURE);\n"
                          "        }\n"
                          "        int ret = pm0_bootloader_probe(port);\n"
                          "        exit((ret == PM3_SUCCESS) ? EXIT_SUCCESS : EXIT_FAILURE);\n"
                          "    }\n\n"
                          "    if (dumpmem_mode) {\n        ")
    path.write_bytes(source.encode("utf-8"))
    return path


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: apply_bootloader_probe.py <upstream-checkout>", file=sys.stderr)
        return 2
    try:
        print(apply(Path(argv[1])))
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"PM0 bootloader probe not applied: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
