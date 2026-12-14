# PM-Zero (PM0)

PM-Zero, shown as PM0 on its compact screen and icon, is a Cardputer Zero interface for the [RfidResearchGroup Proxmark3](https://github.com/RfidResearchGroup/proxmark3) client. It gives the handheld a searchable command catalog, a persistent interactive console, device connection controls, upstream bundle updates, and guided firmware flashing. The client still executes the upstream commands and scripts; PM0 does not rename or reinterpret them.

This is a public source preview. PM0 has launched offline on a stock Cardputer Zero, and an RDV4.01 has passed USB enumeration and read-only identity checks. Firmware flashing, BlueShark, BWM, and Proxmark 5 operation still need physical acceptance. Host tests and a command catalog do not establish that every command or transport works on real hardware. Gh0st OS and generic Proxmark3 hardware remain later validation targets.

## What the app does

- **Connections:** find USB serial candidates, select one explicitly, inspect USB identity and access, scan nearby BlueShark or BWM modules, pair a BlueShark with its PIN, bond a pairing-protected BWM with its six-digit BLE passkey, or enter an upstream `bt:`, `ble:`, `tcp:`, or `udp:` endpoint. Use offline console clears the selection. An optional BWM bridge fallback runs the exact upstream Bleak utility and exposes only a temporary loopback TCP endpoint. USB descriptors are hints, not proof of a firmware model.
- **All commands:** browse every command and script from the exact upstream revision in the installed bundle, or search names, summaries, and full option help without hiding later matches. Select a command to see help, edit its arguments, and send the exact command line. Script entries include static Python dependency hints; [the script audit](docs/SCRIPTS.md) records execution limits and the public redistribution review.
- **Console and graphics:** run the upstream client online or offline in a persistent terminal with live output, completion, history, keyboard editing, and interrupt support. A local graphics bridge displays upstream graph and picture output on the 320 × 170 screen; graph view has pan and zoom. Key commands launched from All commands or the Key activity picker open a live view of keys explicitly reported by upstream, with their sector and source; Esc returns to the raw console.
- **Flash device:** choose a profile and image, probe the selected device with live `hw version`, verify all bundle hashes, review the complete plan, and confirm before the upstream flasher starts. Immediately before writing, PM0 rechecks the device and bundle. Bootrom jobs require a changed Linux USB enumeration before each write; if that evidence is unavailable, PM0 asks for same-device confirmation and checks the identity again before continuing. USB descriptors identify a candidate but cannot prove bootloader mode; the upstream flasher checks its protocol before writing. RDV4 and generic Proxmark3 guided flashing require USB. PM5 first bootrom/fullimage setup requires USB; a later fullimage can use supported BWM wireless transport after explicit confirmation that the same PM5 completed its first USB setup. Guided PM5 fullimage flashing disables the upstream automatic BWM upgrade. The separate BWM module action checks live battery charge and its SHA-512 resource sidecar before writing, then compares the reported module version with the bundled image. PM0 compares post-flash Bootrom and OS versions with the exact selected ELF records and reports main firmware, FPGA, and BWM results separately. A running image write continues in a separate local worker if the PM0 screen exits; reopening PM0 warns about that worker and blocks another flash. Keep power connected, then perform `hw version` and `hw status` verification after a UI restart.
- **Updates:** track upstream `master` by default, or choose a stable release or prerelease. Downloaded bundles are verified and staged. To update without network access on the Cardputer, copy an exact ARM64 PM0 bundle and its `.sha256` file to `~/Documents/PM0/updates/` or `~/Downloads`, then choose **Updates → Import local bundle**. Activation is a separate choice that tests the candidate client against the selected device, or asks for an explicit offline selection. Rollback selects the previous client. A client update never flashes device firmware.
- **Script capability:** the pinned master bundle adapts upstream `theremin.py` to stream HF tune values over the selected client connection. Stable `v4.23346` predates that embedded stream API, so its bundle retains the upstream script, which opens a separate client process. The bundle manifest records which behavior is present.
- **Stable PM5 capability:** upstream stable `v4.23346` contains PM5 bootrom and fullimage source but does not include the BWM firmware image, its SHA-512 sidecar, or the standalone PM5 FPGA resource present on master. PM0 records these absences, leaves BWM and FPGA post-flash checks unproved, and refuses guided BWM upgrade from that bundle. The stable client also predates `--no-bwm`; its fullimage flasher does not have the later automatic BWM upgrade. Use a verified master bundle for the full guided PM5 workflow.
- **Files and themes:** browse readable files and flash logs in the PM0 workspace, press **L** to browse upstream client logs under `~/.proxmark3/logs`, and press **W** to return to PM0 files. Choose from five persistent themes. Terminal Green is the green on black default.

The catalog is revision specific. When a new upstream command appears, a new verified PM0 bundle must be built for that exact upstream SHA. PM0 keeps each verified build immutable, including later PM0 builds from the same upstream SHA, so staging an update cannot replace the files in an active flash plan. PM0's interactive console also accepts commands directly. Some upstream commands require hardware or graphical behavior that must be checked on a real device; catalog presence is not a physical acceptance result.

The upstream client retains its normal history, preferences, and session logging; PM0 does not launch it in incognito mode. To save subsequent decoded terminal output, including text that may not appear in upstream logs, select **Raw console capture** on the home screen and return there to stop it. Capture is off by default, saves up to 32 MiB per file under `~/Documents/PM0/captures/`, and may contain card data or keys. Stopping PM0's capture does not stop upstream session logging. Files larger than 64 KiB can be copied in full with SSH or an SD card.

## Connections and flashing

| Device | Command transport | Guided flash transport |
| --- | --- | --- |
| Proxmark3 RDV4 / RDV4.01 | USB; BlueShark `bt:AA:BB:CC:DD:EE:FF` | USB |
| Proxmark 5 | USB; BWM `ble:AA:BB:CC:DD:EE:FF`, `tcp:host:port`, or `udp:host:port` | First setup via USB; later fullimage via supported BWM transport |
| Generic Proxmark3 | USB where supported by upstream | USB, pending model-specific physical validation |

On Cardputer Zero, set its physical USB switch to **Host** to use USB-A or USB-C1. For early hardware tests, power the Cardputer through USB-C2 while a Proxmark is attached. The Cardputer's bus power budget for these devices still needs measurement. BlueShark and BWM firmware/configuration must support the selected upstream transport. A saved wireless address is not a guarantee that the module is connected.

Before a PM5 bootrom write, PM0 requires the matching, hashed DFU recovery image in the selected bundle. The CI artifact also supplies that image and a SHA-256 sidecar for an external recovery host; PM0 does not perform emergency DFU writes. Arrange a working RDV4 JTAG recovery route before an RDV4 bootrom write. The [acceptance record](docs/ACCEPTANCE.md) lists these prerequisites and the staged physical checks.

An RDV4 running older capabilities v7 firmware cannot answer the current upstream client's normal `hw version` probe. When the selected verified bundle includes the pinned RRG `v4.21611` read-only client, PM0 uses it to read `hw version` and plain `mem info`, then requires an unambiguous live RDV4 model line and a genuine RDV4 flash signature before it offers the RDV4 firmware profile. The old client never flashes. For an **OS fullimage-only** migration, PM0 requires a second, checked adaptation in the current bundled client. After the operator manually reconnects the same RDV4 in bootloader mode, that client reads bootloader version and chip information without starting a flash. PM0 requires bootloader major version 1 or newer, a 512 KiB chip report, matching USB serial, a new USB enumeration, and a verified ELF whose OS segments do not overlap bootrom. It checks these again immediately before starting the current upstream flasher. The bootrom remains unchanged; the current client must report an exact OS image revision match after flashing. An older upstream bootloader advisory may recommend updating bootrom, but this OS-only plan does not write it. If the read-only proof is absent or fails, PM0 blocks this path. A separate guided **bootrom + fullimage** plan remains available when JTAG recovery is arranged; it verifies both components afterward. Bundles without the pinned older identity probe continue to block v7 migration.

PM0 starts offline even when Linux lists unrelated serial devices. Select the intended USB or wireless endpoint in Connections before issuing device commands; **Use offline console** clears the selection. Use **Connections → I** for a USB identity and serial access check. For a BWM with `pm5 bwm ble pairing --on`, select its `ble:` endpoint and press **P** to enter the six-digit passkey; the factory value is `123456`, and PM0 does not save it. A BWM with pairing off can be selected without this step. The pinned Linux upstream client says that direct `ble:<MAC>` connection needs no extra Linux capabilities; its separate name-scanning mode does, and PM0 selects by MAC. If the direct BLE transport fails, select the BWM endpoint and press **B** to start the upstream bridge fallback. It binds only `127.0.0.1` on a temporary port, appears as a separate connection, and stops when you press **B** again, select another device, activate a different client, or exit PM0. Guided flashing is blocked through the bridge until it passes physical tests; select USB or direct `ble:` for a supported PM5 fullimage flash. Firmware selection requires a live `hw version` result from the selected endpoint, so an ambiguous USB VID:PID does not authorize flashing. PM0 blocks a flash if its bundle or device evidence does not match the requested profile. A physical recovery procedure must be available before testing a device flash.

## Build and install from source

The Cardputer Zero runs AArch64 Linux. The CI bundle for a pinned upstream SHA contains its client, command catalog, firmware profiles, matching resources, source tree, and a file hash manifest. Build the APPLaunch package on an ARM64 Debian runner with `python3`, `python3-pil`, `dpkg-deb`, and `dpkg-shlibdeps` from `dpkg-dev` available. The package builder derives the client library dependencies from Debian's symbols and shlibs metadata:

```sh
python3 tools/build_deb.py --bundle /path/to/pm0-bundle-<upstream-sha>-arm64.tar.gz
```

For a local build on a Cardputer Zero, put the temporary package tree on its
main filesystem instead of the small `/tmp` mount, and select gzip to reduce
memory use. The default CI build continues to use xz:

```sh
mkdir -p build/tmp
TMPDIR="$PWD/build/tmp" python3 tools/build_deb.py --compression gzip \
  --bundle /path/to/pm0-bundle-<upstream-sha>-arm64.tar.gz
```

For this checkout, the output is `build/pm0_0.1.14_arm64.deb`. Verify its SHA-256 sidecar, then sideload the locally built package onto the Cardputer Zero and install it:

```sh
sha256sum -c pm0_0.1.14_arm64.deb.sha256
sudo apt install --no-remove ./pm0_0.1.14_arm64.deb
sudo udevadm control --reload-rules
```

Replug the USB Proxmark after installing the rule. Launch **PM-Zero** through APPLaunch. The package places an app-scoped launcher and image under `/usr/share/APPLaunch/`, and a `pm0.rules` rule under `/usr/lib/udev/rules.d/`. The `pm0` CLI launches the UI; `pm0-update` controls client bundles. A package built without `--bundle` is a UI development package with no upstream client or firmware.

Public source access does not yet include a released ARM64 client and firmware bundle. For a local developer build, supply an exact bundle and adjacent `.sha256` file from an authorized build, copy both to `~/Documents/PM0/updates/` or `~/Downloads`, then choose **Updates → Import local bundle** in the app. The same offline staging and activation flow is available from SSH:

```sh
pm0-update --bundle /path/to/pm0-bundle-<upstream-sha>-arm64.tar.gz
pm0-update --status
pm0-update --activate <upstream-sha> --port /dev/ttyACM0
```

`--activate <upstream-sha> --offline-select` is an explicit selection when no device is connected. A failed handshake leaves the current client selected. Once public bundles exist, the app and `pm0-update --channel master` can download the verified bundle for the selected upstream revision; the Cardputer does not store a GitHub token. `pm0-update --rollback` selects the previous client. Bundles downloaded or staged for updates are stored under `~/.local/share/pm0/client/`; saved endpoints and appearance settings are under `~/.config/pm0/`. Set `PM0_PM3_BIN=/absolute/path/to/client/proxmark3` to run a separately installed client for command development; guided flashing requires a verified PM0 bundle.

The local picker accepts only `pm0-bundle-<40-character upstream SHA>-arm64.tar.gz` files. Keep the matching `.sha256` file beside the archive; press **R** in the picker to refresh after copying files. PM0 checks that digest and every file listed in the bundle manifest before staging; choose files from a source you trust because the sidecar alone does not authenticate who built them. If a mounted removable drive holds the bundle, copy both files into one of the two import folders first. Client and firmware commands work offline after activation; discovering and downloading a newer upstream build uses network when available.

After physical acceptance and redistribution review, guarded CI can build exact-SHA bundle assets for upstream master, stable, and prerelease channels. Artifact publication also requires an explicit redistribution review setting and a clear source notice report for the selected upstream SHA; internal builds identified nine upstream files for review. A new upstream revision can appear before its PM0 bundle is available; the updater reports that gap and keeps the current client selected. Development uses local bundle sideloading.

## Controls

Use the printed arrow keys with Fn, or F/X/Z/C on menus. Enter selects and Esc returns. In the command catalog, S opens search, Up/Down moves one command, and Fn+Left/Right moves one five-row page; PageUp/PageDown also pages. In Connections, D removes a saved endpoint, I shows USB details, P pairs a selected BWM BLE endpoint, and B starts or stops its local bridge fallback. In Files, L opens upstream client logs and W returns to PM0 files. In the interactive console, Fn+Up scrolls to earlier output one line at a time and Fn+Down scrolls toward the live prompt. Fn+L/M (PageUp/PageDown) jump eight lines; Fn+N (End) returns to live output. The upstream terminal still receives Tab for completion, Ctrl+P/N for readline command history, Left/Right and Home/End/Delete for cursor editing, Ctrl plus other letters for their terminal controls, Ctrl+[ for Escape, and Ctrl+C for interrupt. On the guided flash screen, Enter answers only a displayed upstream confirmation prompt. Ctrl+C can decline that prompt or cancel while waiting for a reconnect; it is ignored while the flasher runs without a prompt. Keep the app, device, and Cardputer power on until the flasher finishes. Key activity offers editable `hf mf autopwn`, `hf mf fchk`, `hf mf chk`, `hf mfp chk`, and `hf iclass chk` workflows; they can also be launched from All commands. Fn+Up/Down chooses a reported key, Fn+Left/Right pages by two keys, and Esc shows the exact console output and any interactive prompts. A measured progress bar appears only for phases where upstream reports a count. Graph view uses left/right to pan and up/down to zoom.

## AppStore acceptance

The `app-builder.json` listing and host-rendered screenshots are a submission scaffold. Before the first Cardputer Zero AppStore submission, the stock OS package needs physical USB and wireless tests on the RDV4.01 and PM5, safe bootrom/fullimage flash and recovery checks for both, a command catalog audit against the pinned upstream revision, a package policy and size preflight, real device screenshots, and a video of the app running on a real device. The [AppBuilder listing schema](https://github.com/CardputerZero/AppBuilder/blob/main/docs/APP_BUILDER_JSON.md) requires a four-character share code and real device video for the first release. PM0's proposed code is `PM00`, subject to store availability. Public build artifacts and publishing require `PM0_HARDWARE_ACCEPTED=true`, `PM0_REDISTRIBUTION_REVIEWED=true`, and a clear source notice report for the selected upstream revision.

Run host checks with `python3 -m unittest discover -s tests -v`. Source, credits, and upstream modifications are described in [NOTICE.md](NOTICE.md).
