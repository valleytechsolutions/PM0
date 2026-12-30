# PM-Zero (PM0)

<img src="packaging/icon.png" width="128" alt="PM0 black and gold crown">

PM0 puts the [RfidResearchGroup Proxmark3 client](https://github.com/RfidResearchGroup/proxmark3) on the Cardputer Zero's screen and keyboard. It provides an offline command catalog, a persistent console, USB and wireless connection setup, local file viewers, upstream bundle management, and guided firmware updates. Commands keep their upstream names and arguments.

**PM0 is a public source preview.** An RDV4.01 has passed a guarded USB OS-only migration on stock Cardputer Zero OS. This does not establish complete device, transport, script, or command compatibility. The latest smartcard image failed its post-update check and was rolled back to the previously responding v4.42 image. BlueShark pairing remains unresolved on the test unit. Proxmark 5/BWM, generic PM3, bootrom writes, and the complete on-screen flash flow still need physical acceptance. See [current status](docs/wiki/Status-and-limitations.md) and the [acceptance record](docs/ACCEPTANCE.md).

## See the interface

The current source preview is **0.1.26**. It adds a short reconnect check for one previously verified Bluetooth module, direct retry/rescan controls, and review fixes for rollback, appearance settings and package size reporting. See the [code review and remaining release blockers](docs/REVIEW.md) and [store submission status](docs/wiki/Store-submission.md). This source revision has not yet passed new on-device acceptance or been submitted to the store.

Native **320 × 170**, lossless previews rendered by PM0 with isolated example state. These images document the interface; physical acceptance is recorded separately. Open the [complete illustrated tour](docs/wiki/Visual-tour.md) for captions, all five themes, controls, and task instructions.

| Home | Command search |
| --- | --- |
| ![Offline Home menu in Terminal Green](screenshots/home.png) | ![Hardware-command catalog search from the reviewed bundle](screenshots/commands.png) |
| **Connections** | **Client updates** |
| ![Connection actions with no private devices listed](screenshots/connections.png) | ![Master channel and client staging, activation and rollback controls](screenshots/updates.png) |
| **On-device help** | **Daylight theme** |
| ![Built-in Help and controls reference](screenshots/controls.png) | ![Daylight home with dark text on a light background](screenshots/theme-daylight.png) |

[All 17 screen previews and their provenance](screenshots/README.md) · [Scalable crown](packaging/icon.svg) · [4096-pixel crown PNG](packaging/icon-4096.png)

## Start here

1. Read [Getting started](docs/wiki/Getting-started.md) for installation and a first offline check.
2. Use [Connections](docs/wiki/Connections.md) to select your USB device or set up Bluetooth.
3. Read [Controls](docs/wiki/Controls.md) for the Cardputer keyboard, scrolling, paging, and on-device help.
4. Use [Commands and catalog](docs/wiki/Commands-and-catalog.md) to understand exact command coverage and its limits.
5. Follow [Offline use and updates](docs/wiki/Offline-use-and-updates.md) and [Firmware and recovery](docs/wiki/Firmware-and-recovery.md) before changing the selected client or device firmware.

The [documentation home](docs/wiki/Home.md) also covers [every Home menu feature](docs/wiki/Feature-reference.md), [files, settings and backups](docs/wiki/Files-and-privacy.md), [maintenance and support](docs/wiki/Maintenance-and-support.md), [architecture](docs/wiki/Architecture.md), troubleshooting, development, and credits. The same pages are maintained for the [GitHub wiki](https://github.com/valleytechsolutions/PM0/wiki).

## What is included

| Area | PM0 behavior |
| --- | --- |
| Command catalog | Search exact command paths, summaries, and full help from the installed source-pinned bundle; browse script filenames and dependency hints. |
| Interactive console | Persistent upstream terminal, completion, command history, editing, interrupt handling, and scrollback. The console uses the selected endpoint and can also run offline. |
| Connections | USB candidates and serial-access checks; quick reconnect to one verified saved module, automatic BlueShark/PM5 discovery, a chooser for multiple matches, pairing, and live hardware verification before remembering a connection. Retry, rescan and Console access are available directly from the result screen. |
| Local diagnostics | System check and `pm0-doctor` inspect local installation and bundle state without opening a Proxmark or pairing a radio. |
| Display and navigation | Five themes with green-on-black as default, a black and gold PM0 crown, contextual controls help, page navigation, local graph/picture viewing, and graph pan/zoom. |
| Files and observations | Local saved-file browsing, bounded raw block viewers, explicit observation saving, and exports with SHA-256 sidecars. A matching ID or plausible file layout is not proof of a complete card read. |
| Workflow interface | Editable guides use the installed client's exact commands. Their presence is not evidence of physical acceptance. The [RaspyJack comparison](docs/RASPYJACK.md) records the scope of the interface inspiration. |
| Client updates | Master, stable, and prerelease selection; exact-SHA bundles; local import; staged activation; previous-client rollback. Firmware is a separate action. |
| Guided flashing | Device identity, bundle integrity, profile checks, review and confirmation, upstream flasher progress, and post-update verification. Device-specific transport and recovery restrictions apply. |

The tested RRG master bundle at `c2bde38b30870ef98ef8bba6b6763f6b113b3d86` indexed **1,141 executable command paths and 130 scripts**. These are inventory results for that revision, not a claim that every function has run successfully on every device. New upstream revisions need a new inventory and acceptance run. The [script audit](docs/SCRIPTS.md) separates indexing, syntax checks, dependencies, and actual execution.

## Devices and transports

| Device | Connection paths in the interface | Guided firmware path |
| --- | --- | --- |
| Generic Proxmark3 | USB | USB; hardware acceptance pending |
| RDV4 / RDV4.01 | USB; BlueShark Bluetooth Classic | USB; one RDV4.01 OS-only migration verified |
| Proxmark 5 | USB; BWM BLE; supported BWM network endpoint | First setup by USB; later supported wireless fullimage path requires prior USB setup and verification |

These are implemented paths, not a blanket certification. Bluetooth names and USB descriptors identify candidates; live hardware responses select a firmware model.

## Build and install

A usable offline package needs the exact client bundle and matching resources. A UI-only build has no upstream client or firmware. Public source access currently does **not** imply a public ARM64 binary bundle or AppStore release is available.

On an ARM64 Debian build machine with Python 3, Pillow, `dpkg-deb`, and `dpkg-shlibdeps` available, build from a verified bundle:

```sh
python3 tools/build_deb.py --compression gzip \
  --bundle /path/to/pm0-bundle-<upstream-sha>-arm64.tar.gz
```

For this checkout, the resulting package would be `build/pm0_0.1.26_arm64.deb`; this is a build output name, not a published download. Copy the reviewed package and sidecar to the Cardputer. In the directory containing both files:

```sh
sha256sum -c pm0_0.1.26_arm64.deb.sha256
sudo apt install --simulate --no-remove ./pm0_0.1.26_arm64.deb
sudo apt install --no-remove ./pm0_0.1.26_arm64.deb
sudo udevadm control --reload-rules
```

Review the simulation before installing. Launch **PM-Zero** from APPLaunch. The [installation guide](docs/wiki/Getting-started.md) explains offline preparation, paths, USB access, and the distinction between the Linux shell and Proxmark console.

Run source tests with:

```sh
python3 -m unittest discover -s tests -v
```

Builds and tests establish software properties; the [physical acceptance checklist](docs/ACCEPTANCE.md) records what remains to be checked on hardware. Public bundled releases remain gated by hardware acceptance and the unresolved upstream redistribution review, including nine source files with restrictive-use notices.

## Credits and contribution

PM0 is maintained by Valleytech Custom Solutions under [GPL-3.0-only](LICENSE), with file-specific notices retained where applicable. It builds on RRG/Proxmark3, adapts Quartermaster's Cardputer display and keyboard code, vendors PyAmiibo 0.2 with its original license, and uses RaspyJack's Proxmark interface ideas without copying its implementation or artwork.

Read [NOTICE](NOTICE.md) and the [credits and provenance registry](docs/CREDITS.md) for project links, retained authorship, licenses, dependency credits, checked bundle adaptations, and known provenance gaps. PM0 is independent of those projects; its crown is a distinct PM0 mark and does not imply endorsement.

For contributions, read [Development](docs/wiki/Development.md). Reports should identify the PM0 version, selected upstream revision, device family, transport, expected result, and actual error. Keep credentials, card data, and personal device identifiers out of public reports.
