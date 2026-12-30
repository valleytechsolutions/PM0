# Firmware and recovery

A client update and a device firmware update are separate operations. **Updates** selects a verified RRG bundle. **Flash device** prepares a device-specific write after checking its live identity, selected bundle, target images, transport, and recovery prerequisites.

The interface contains guarded paths for generic PM3, RDV4/RDV4.01, and PM5. Only the recorded RDV4.01 USB OS-only migration has physical write verification so far. The complete on-screen flash flow, generic PM3, PM5/BWM, wireless writes, and bootrom writes remain acceptance work.

## Choose the correct component

| Component | Meaning | Important constraint |
| --- | --- | --- |
| Main OS / fullimage | Proxmark application firmware | Must match the live hardware model and selected client bundle. |
| Bootrom | USB bootloader and startup code | A failed write can remove the normal USB recovery route; prepare external recovery first. |
| RDV4 smartcard module | Separate SIM/smartcard controller firmware | Main OS flashing does not update or prove this module. |
| PM5 BWM | Separate Bluetooth/Wi-Fi module | Uses its own supported image, battery/identity checks, and version verification. |

USB descriptors, a product name, and a successful process exit do not prove a correct update. The final check needs a live hardware response matching the expected firmware.

## Before writing

1. Save the currently working client/bundle and record `hw version` and `hw status` privately.
2. Keep the Cardputer powered through USB-C2, use a reliable data cable, and close other applications using the Proxmark.
3. Verify the selected bundle's hashes and hardware profile.
4. Confirm the external recovery route for the component being changed.
5. Review the exact model, endpoint, component selection, source SHA, and image information in the flash plan before confirmation.

For RDV4 bootrom changes, a working RDV4-compatible JTAG interface, wiring, and procedure are prerequisites. Defer a bootrom write when that route is unavailable. See the [RRG JTAG recovery notes](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/jtag_notes.md).

For PM5 bootrom changes, retain the matching verified recovery image and provenance, plus an external host with `dfu-util`. PM0 does not perform emergency DFU writes. Use the [RRG PM5 getting-started and recovery guide](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/PM5_Start_Here/Getting_Started_With_PM5.md). BWM recovery is separate from main PM5 recovery.

## Guided flow

1. Select the intended device in **Connections** and read its live identity.
2. Open **Flash device** and choose only the intended component.
3. Let PM0 complete preflight. If evidence is incomplete, resolve the reported cause before retrying.
4. Review the plan and explicitly confirm it.
5. Follow the current on-screen reconnect/button instructions. Do not reconnect early or interrupt power during a write.
6. After the requested normal reconnect, verify the reported main/module versions and basic hardware status.

PM0 uses a detached write supervisor and performs another bundle/device check before writing. Host tests cover failure handling; they do not establish every physical interruption or recovery behavior.

## RDV4 transport and older firmware

RDV4 guided flashing is USB-only. BlueShark is for normal client communication, not an alternative RDV4 firmware-write transport.

An older capabilities-v7 RDV4 can use the bundle's separately pinned, read-only legacy identity probe. PM0 requires the live RDV4 model, genuine signature, same-device USB evidence, fresh bootloader enumeration, bootloader version, chip capacity, and checked OS image layout before permitting the OS-only migration. Missing proof stops the plan. That migration supplies a fullimage without unlocking or rewriting bootrom.

The exact button sequence depends on the running bootloader. Follow the current prompt and upstream instructions; an older bootloader can require the button held through the write. An advisory to update bootrom does not by itself satisfy the recovery prerequisites.

## PM5 and wireless restrictions

PM5 initial firmware setup is through USB using the upstream hardware preparation steps. A later supported direct BLE/network **fullimage-only** update requires prior USB setup and stable processor-identity evidence before, during, and after the write. A wireless address alone is insufficient. Wireless bootrom writes are blocked.

The optional loopback BLE bridge is not a guided-flash endpoint. A BWM update also requires the bundled image, compatible transport, sufficient reported battery charge, and live post-update module version. Older stable bundles may lack the required BWM/FPGA resource; selecting that bundle does not create it. Consult the pinned [RRG BWM guide](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/PM5_Start_Here/PM5-BWM-USAGE.md) for the device-specific requirements.

## Current result and module limitation

The RDV4.01 main OS was successfully migrated to RRG `c2bde38b30870ef98ef8bba6b6763f6b113b3d86`, with flasher readback and live version/status verification. Its bootrom was retained.

A separate `sim024.bin` smartcard update reported write/readback success but failed the live module-version check, including after a full power cycle. The verified official older `sim014.bin` was restored and the module again reported v4.42. The latest smartcard image is **not accepted** on this unit. Do not repeatedly reflash it based only on its updater's success text.

The [acceptance record](../ACCEPTANCE.md) keeps the detailed evidence and remaining checks. [Status and limitations](Status-and-limitations.md) summarizes release readiness.
