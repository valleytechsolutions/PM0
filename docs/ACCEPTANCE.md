# PM0 acceptance record

PM0 targets the stock Cardputer Zero OS first. Complete this record on a real
Cardputer Zero with the owner's RDV4.01 + BlueShark and Proxmark 5 + BWM. Record
the PM0 commit, upstream commit, package SHA-256, OS version, device firmware
versions, and test date before changing a device. Preserve the original client
bundle and a known working USB recovery path.

Host unit tests and an ARM64 package build do not establish hardware acceptance.
Public source availability does not mean the device features are physically
verified. Do not publish an AppStore package on host evidence alone.

## Recorded physical evidence

On 2026-12-15, PM0 0.1.23 (`079b6cd72979c031e763b96a745243b76eb1787f`)
completed a USB OS-only migration of the owner's RDV4.01 on the stock Cardputer
Zero. The selected RRG source was `c2bde38b30870ef98ef8bba6b6763f6b113b3d86`.
PM0 verified the old v7 device's model and genuine RDV4 signature, then checked
a new same-serial USB enumeration, bootloader 1.0.0, and 512 KiB chip capacity.
The guarded backend supplied one fullimage with no bootrom unlock flag.

The upstream flasher exited 0 and read back all 475,427 written bytes. After a
normal USB reconnect, `hw version` and `hw status` completed through the current
client; PM0 reported `complete=true`, `os_match=true`, and `revision_match=true`.
The OS became `v4.23346-1839-gc2bde38b3`, while bootrom remained
`v4.21611-321-gc7b95a94e`. The fullimage SHA-256 was
`486b3abd00f7a00a27287b25d0504478cd308867e7afbafded4dd77012cfd4a7`;
the PM0 package SHA-256 was
`77ea8472974001d1cfb13667f132c312266056bd81c42741bd28d4ed03317cd3`.

This result covers the guarded backend and this USB migration. It does not
complete the on-screen flash workflow, later firmware updates, bootrom writes,
BlueShark, PM5/BWM, or recovery acceptance below. The separate smartcard module
still reported v4.42 as outdated and was not updated by this operation.

A separate smartcard-module update on the same date used the SHA-512-verified
`sim024.bin` from that bundle. The updater reported successful write/readback,
but `hw status` could not read the module version, including after a full power
cycle. The official `sim014.bin` from RRG revision
`7bdd6760a2950a5fdc99126f515c567570c4aade` was restored after verifying its upstream
SHA-512 sidecar; `hw status` again reported v4.42. The latest smartcard-module
update is **not accepted** on this unit. Its main RDV4 OS remains at the updated
revision above. Do not equate an updater success message with a working module.

## Environment and installation

- [ ] On the stock Cardputer Zero, record `cat /etc/os-release`,
  `dpkg --print-architecture`, `python3 --version`, and `df -h /`.
  Copy the package and its `.sha256` file to the device and run
  `sha256sum -c pm0_0.1.24_arm64.deb.sha256` before installation.
  Run `sudo apt install --simulate --no-remove ./pm0_0.1.24_arm64.deb`; confirm that its
  dependencies resolve and that no unrelated packages would be removed. Save
  the output. CI simulates installation on Debian Trixie ARM64, which does not
  prove resolution on the device's exact stock image.
- [ ] Install the ARM64 `.deb` on stock Cardputer Zero OS through its package
  installer; launch PM0 from APPLaunch with the built-in screen and keyboard.
- [ ] Confirm 320 × 170 rendering, readable scrolling and focus, all five
  themes, the default green-on-black theme, the black and gold PM0 crown in
  APPLaunch and the app header, suspend/resume, and clean exit.
- [ ] Confirm the USB Host switch is set right/down; use USB-C2 for external
  power during USB tests. Verify the PM0 user can open the discovered serial
  device without root.
- [ ] Start PM0 offline. Confirm the bundled catalog opens, contains the
  generated command count for the pinned upstream client, pages five entries
  with Fn+Left/Right, can search its first and last entries, and opens complete
  help. Confirm scripts from `luascripts`,
  `cmdscripts`, and `pyscripts` are indexed when built with Python support.
  For the tested `c2bde38b3087` master bundle, compare its 1,141 exact
  executable command paths and 130 staged script paths with the installed
  catalog; confirm no command lacks its full help. Recalculate these counts
  for any newer upstream revision rather than assuming they stay fixed.
- [ ] Start with an unrelated USB serial candidate present. Confirm PM0 stays
  offline, explicitly selecting a discovered Proxmark binds the console, and
  Connections > Use offline console returns it to offline mode.
- [ ] In the interactive console, run offline `help`, `prefs show`, a command
  with arguments, Fn+Up/Down scrollback, command history through Ctrl+P/N,
  Ctrl-C, and a script. Check output capture,
  errors, file save location, graph, and picture rendering. Compare behavior
  with the same pinned client in a Linux terminal.
- [ ] From All commands and the Key activity picker, launch each tracked key
  workflow (`hf mf autopwn`, `hf mf fchk`, `hf mf chk`, `hf mfp chk`,
  `hf iclass chk`) on a
  permitted test tag. Verify
  the Key activity view shows full key values, sector and source only when
  upstream reports them, and shows a count-based bar only for phases with
  measured progress. Page through more than two reported keys, then press Esc
  once to inspect raw output and answer any upstream prompt. Compare every
  displayed value with that raw output; check all five themes for legibility.
- [ ] Browse all six Field workflows categories, including the last page of
  each, on the Cardputer keyboard. Confirm each guide shows the exact command
  from the installed upstream catalog, an absent command is blocked, and the
  selected USB or Bluetooth connection is used. With owned test tags, check
  LF search, continuous EM410x/HID and ISO14443-A reading, HF/LF capture,
  `trace save`, `data save`, and trace review, iCLASS reader/dump, Classic key
  recovery and key check, Classic block/sector reads and dumps, offline
  `hf mf view -f` of a saved dump, Ultralight reads and dumps, all three NDEF
  read paths, and APDU/EMV reads against raw console output. Check the saved
  binary trace, LF samples, or card dump separately from the field session
  text; a text save alone does not establish a device capture.
- [ ] On a compatible sacrificial magic Classic card, compare `hf mf info`,
  `hf mf cview`, and a named `hf mf csave -f NAME` dump with the raw upstream
  client. Check that `hf mf cload` requires an explicit file or emulator source
  and an on-device confirmation. Check that the UID guide rejects malformed
  values and the wipe option; if a UID write is tested, read the card again to
  verify its actual UID and memory on the intended target.
- [ ] With an owned DESFire test card, compare the RRG `hf mfdes info`,
  `getversion`, `lsapp`, `getfilesettings`, and `read` guide output against the
  raw client. Confirm file guides reject a missing or malformed 3-byte AID or
  1-byte file ID, and distinguish a card's authentication refusal from an empty
  file. The RaspyJack DESFire screen uses a different reader transport.
- [ ] Run one ISO14443-A APDU guide on a permitted card. Confirm its command
  selects the card with `-s` and drops the RF field afterward; reject a guided
  `-k` command that would leave the field active. Compare the complete response
  and status words with the raw upstream console.
- [ ] In APDU explorer, enter a permitted command APDU, including spaced hex.
  Browse all 11 named examples with the Cardputer keys, inspect one, and
  confirm it pre-fills an editable command without sending anything.
  Verify the selected client receives exactly one `hf 14a apdu --select -d`
  command, that an explicit upstream `<<<` response is needed before PM0 shows
  a status word, and that the result agrees with the raw console. Reject odd
  digits, nonhex input, and a second submission while the first command is
  active. Confirm the RF field is off after the command and after interrupting
  it; an automated multi-command scan is not part of this acceptance step.
- [ ] With no Proxmark selected, use the guides for `trace list`, `data save`,
  and `trace save -1 -f NAME`; confirm other device-dependent guides stay
  blocked. Switch to an older verified client bundle and confirm a guide
  missing from that bundle's catalog is blocked before sending a command.
- [ ] Confirm the field activity screen displays only labelled facts present
  in the raw output, that Ctrl+C interrupts a continuous operation, and that
  S saves a private, bounded session file only when requested. Check that
  notebook entries are built only from explicit EM410x, HID, Indala, or
  ISO14443-A reader/info output; deduplicate repeat reads; show source
  evidence; warn at the 500-record limit; and persist IDs only after S in the
  notebook. Field S must save terminal text without saving notebook IDs.
  Restart PM0 and verify the saved entries reload. Check malformed,
  ambiguous, and missing decoder output does not create a tag record.
- [ ] Open Saved cards offline. Browse notebook IDs and exact RRG save files in
  the upstream dump folder from `~/.proxmark3/preferences.json`, or the home
  fallback when that setting is missing, plus PM0/dumps. Set a custom RRG dump
  path and confirm PM0 reads direct files there; malformed, relative, missing,
  or symlinked path settings must fall back safely. Export one ID
  with X and confirm the output is PM0 observation JSON with its original
  evidence, clearly identified as an ID rather than card memory. Export one
  upstream binary dump with X, compare every copied byte to its source, and
  check its SHA-256 sidecar. Confirm the browser ignores symlinks and does not
  alter the source. Do not treat either export as a Flipper `.nfc` conversion.
- [ ] From Saved cards, press I on an exact 1024-byte raw `.bin` file and an
  exact 4096-byte raw `.bin` file. Compare sector numbers, block numbers,
  offsets, hex bytes, and literal data-block ASCII with the original bytes;
  ensure trailer key bytes are not rendered as ASCII. Check the final sector
  of both layouts, reject truncated and oversized files, and confirm the
  viewer needs no Proxmark connection and never changes the source file.
- [ ] From Saved cards, press B on a direct raw `.bin` file containing 24–2,048
  bytes in eight-byte blocks. Compare each block number, offset, and hex byte
  with the original, including the last block. Confirm Left/Right pages the
  list and the viewer works with no Proxmark connected. Reject misaligned,
  undersized, oversized, and symlinked files; confirm no source-file change
  or terminal command. The UI must label this an iCLASS *candidate*, without
  claiming a successful read, decrypted data, or a credential.
- [ ] Before any LF or HF tag write or active reader test, confirm missing or
  malformed input is rejected and Esc cancels without sending a command. On
  a sacrificial writable tag and isolated test reader, exercise the explicit
  confirmation. Prefill an LF clone and emulation from a notebook record;
  after cloning, remove the original and run a separate readback with only
  the candidate tag present. Confirm that readback closes the earlier client
  session, starts a fresh one, and stays unverified until the new client prompt
  follows its read output. Check matched, mismatched, and unverified states
  against explicit same-protocol upstream output. For saved HF UIDs, verify
  a separate `hf 14a reader` compares only the UID and offers no clone action.
  Stop each emulation or
  reader test. Separately verify Classic/Ultralight block, NDEF, format, and
  restore writes on compatible test cards. Record any upstream option or output
  differences for the pinned client revision. Do not count a successful
  command exit as proof that a clone matches the intended ID.
- [ ] With the pinned master bundle, a selected Proxmark, and a working
  Cardputer audio output, run `script run theremin.py`. Confirm live HF tuning
  changes the sound through the selected USB or wireless connection, then stop
  the continuous command and confirm the audio device and client return to an
  idle state. Record the audio output device and whether Enter or Ctrl-C
  stopped it cleanly. Stable `v4.23346` retains upstream's separate-client
  script; record its behavior separately and do not count it as selected-link
  streaming acceptance.

## Recovery prerequisites before any firmware write

- [ ] Keep a known working USB cable, an external Linux recovery host, and the
  current working client and firmware available. Record the device's original
  `hw version` and `hw status` before selecting a new image. Test that the
  recovery host can see the device over USB without writing firmware.
- [ ] Before an RDV4.01 bootrom write, arrange an RDV4-compatible JTAG interface,
  wiring, and OpenOCD procedure. USB flashing can recover a failed fullimage
  while the bootloader still works; a damaged bootloader can require JTAG.
  Use the [upstream JTAG recovery notes](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/jtag_notes.md).
  Defer the bootrom write if this recovery route is unavailable.
- [ ] Before a PM5 bootrom write, save the verified
  `pm0-pm5-recovery-<upstream-sha>.bin` from the same pinned build and its
  `.sha256` and `provenance.json`. Run `sha256sum -c` on its sidecar, confirm
  that its SHA-256 equals the bundle's file hash for the path named by
  `profiles.pm5.recovery`, and retain an external host with `dfu-util`.
  PM0 does not perform emergency DFU writes. Follow the
  [upstream PM5 DFU recovery procedure](https://github.com/RfidResearchGroup/proxmark3/blob/master/doc/md/PM5_Start_Here/Getting_Started_With_PM5.md)
  if USB bootloader flashing cannot recover the PM5. Keep the BWM recovery
  procedure from the pinned BWM usage guide separately: a BWM that no longer
  responds cannot be repaired through the guided BWM command.

## RDV4.01 and BlueShark

- [ ] In Connections, use **Connect Bluetooth** or C. With one nearby named
  BlueShark, verify scan, pairing, live hardware verification, and endpoint
  saving complete without entering an address. With both BlueShark and BWM
  advertising, verify PM0 asks which one to connect. An unrelated HC-05 or a
  stale cached device must not be selected automatically. Check a changed PIN,
  unavailable adapter, weak signal, and failed live identity without a false
  Connected result. Verify the same flow works without Internet access.
- [ ] With the RDV4.01 connected by USB, record the USB port and the live
  `hw version` and `hw status` output. Confirm PM0 identifies the RDV4 platform
  from the live version response before offering the RDV4 firmware profile.
- [ ] If the current client reports capabilities v7 instead of its expected
  version, confirm the selected bundle contains a hashed legacy probe built
  from RRG `v4.21611` (`aaacc75e9fc4eb8d0bca4d834423a57f9b90f36f`).
  Verify its read-only `hw version` reports `Device... RDV4` and
  `Firmware... RDV4`, then plain `mem info` reports both
  `Signature... ( ok )` and `Genuine Proxmark3 RDV4 signature detected`.
  Record the USB serial and enumeration across both reads. A capabilities
  match by itself does not prove that the running firmware came from that
  exact older release. Confirm PM0 refuses the legacy migration if either
  model or signature evidence is missing, the USB instance changes, or the
  legacy client hash differs from the selected bundle.
- [ ] Run a non-writing HF/LF search and `hw tune`; verify console and quick
  action output match the pinned upstream client.
- [ ] Pair BlueShark with its actual PIN. Connect via `bt:<MAC>`, run
  `hw version`, `hw status`, an HF/LF read, and a script. Disconnect/reconnect
  and repeat. Verify PM0 refuses RDV4 firmware flashing over Bluetooth.
- [ ] Record the pre-flash firmware version and a backup/recovery route. For a
  v7 device, test the guided USB **fullimage-only** migration with the checked
  read-only bootloader probe. Reconnect the same RDV4 in bootloader mode and
  require a changed USB enumeration with the same serial. Confirm the probe
  reports bootrom mode, bootloader major version at least 1, and a 512 KiB
  chip from its raw chip ID before any write. Confirm the hashed fullimage's
  ELF load segments stay outside bootrom and span the reviewed OS flash layout.
  If any proof is missing, PM0 must refuse to start the flasher. Confirm the
  flasher receives exactly one fullimage and no `--unlock-bootloader` argument.
  Follow upstream's RDV4 button and LED instructions; an older bootloader may
  require the button held throughout the write. The upstream flasher may advise
  a bootloader update while this OS-only plan keeps bootrom unchanged. Reconnect
  and prove the OS revision matches the selected image with the current client;
  then test `hw status`, USB commands, and BlueShark.
- [ ] If a bootrom update is required, arrange working JTAG recovery first and
  separately test guided USB bootrom + fullimage. Verify both components with
  the current client afterward. PM0 must refuse legacy bootrom-only flashing.
- [ ] Once the RDV4 is running current compatible firmware, test a later
  fullimage-only guided update. Only choose bootrom separately when required
  and after the JTAG recovery prerequisite above is met.
  Confirm the app checks fresh bootloader enumeration and same-device
  confirmation before the first write and between images, including a changed
  USB port. Reconnect, verify both versions, and repeat a
  USB and BlueShark command. Never infer the firmware family from VID:PID.

## Proxmark 5 and BWM

- [ ] Record the 96-bit `Processor Unique ID` printed by `hw version` before a
  guided BLE or Wi-Fi PM5 fullimage flash or BLE BWM upgrade. PM0 must see the
  same ID at final preflight, in the detached write supervisor, and after the
  reconnect. If older PM5 firmware does not report that ID, use USB for the
  guided update; a matching model or wireless address alone does not prove
  physical identity. Verify through the same wireless endpoint used to write.
- [ ] With the PM5 connected by USB, record live `hw version` and `hw status`.
  Confirm the app selects the PM5 profile from the live response and rejects a
  mismatched RDV4 profile.
- [ ] For a first PM5 flash, confirm the PM5 DFU recovery prerequisite above.
  Remove the BWM and battery as upstream directs, use the USB port beside the
  yellow button, and follow the bootrom +
  fullimage flow. Confirm the app requires fresh bootloader evidence before
  the first write and between steps, including a changed USB port. Keep the BWM
  and battery removed through fullimage. Confirm PM0 reports main firmware and
  FPGA results from post-flash `hw version` and `hw status`, while the BWM remains
  pending until its separate battery-checked upgrade.
- [ ] Install or upgrade the BWM using the matching firmware and SHA-512 file
  from the same pinned build, following the BWM-specific guided action. Verify
  its reported version and that it remains usable after power cycling.
- [ ] Connect through BWM `ble:<MAC>` and run `hw version`, `hw status`, an
  HF/LF command, and a script. If Wi-Fi is configured, repeat on
  `tcp:<host>:18888` and `udp:<host>:18888`.
- [ ] From Advanced > Connect BWM Wi-Fi, choose a PM5 USB
  `/dev/serial/by-id` entry or direct BWM BLE link. Confirm a live identity
  check recognizes PM5 on that selected link and, for USB, its serial and
  enumeration stay stable before any Wi-Fi command is sent; an RDV4, offline
  console, unrelated or reassigned USB serial device, or unsupported endpoint
  must be refused. Enter a
  throwaway test SSID and password, check that the password screen masks every
  character and the confirmation screen never shows the password, then cancel
  once without changing BWM settings. Repeat and confirm the guide runs one
  private `--incognito` upstream client, sends the credential through stdin
  rather than process arguments or environment, and leaves it out of PM0
  screens, captures, session files, and upstream client logs. Check success,
  rejection, timeout, and disconnect paths for credential leaks. A reported
  address is only a setup result; press A to save its `tcp:` endpoint to
  Connections or Esc to leave it unsaved. Connect to that endpoint and verify
  `hw version`, `hw status`, and a read command over the actual Wi-Fi link.
  Confirm a later reconnect works. Record the tested BWM firmware and network.
- [ ] If direct `ble:<MAC>` fails, select the BWM in Connections and press B to
  start the optional upstream BLE bridge. Confirm its TCP listener binds only
  `127.0.0.1`, `hw version` and a non-writing command work through the bridge,
  guided flashing refuses that endpoint, and pressing B or leaving PM0 closes
  the listener and the BLE connection. Repeat after a forced BLE disconnect
  and a simulated bridge BLE write error; neither may leave a selectable live
  bridge connection.
- [ ] Enable BWM BLE pairing over a working USB connection with a recorded
  six-digit passkey. In PM0 Connections, select the BWM `ble:` endpoint, press
  **P**, enter that passkey, and confirm the bonded BLE connection can run
  `hw version`. Disconnect and reconnect to confirm the bond persists.
- [ ] With a previously USB-flashed PM5, flash a later **fullimage only** over
  BLE. Repeat over Wi-Fi only if the BWM and network support it. Reconnect and
  verify main firmware and FPGA results, check the separate BWM status, and
  repeat a command. Confirm wireless bootrom requests are blocked and PM0 asks
  for prior USB setup confirmation before wireless fullimage preflight.
- [ ] Exercise non-writing failure paths: select a mismatched firmware profile,
  an inaccessible port, and a deliberately altered staged test copy of a bundle.
  Confirm each stops before a write and leaves the current client selected.
  In a simulated read-only `hw version` probe, change or remove the USB serial
  or enumeration between the before/after samples; PM0 must reject the plan.
  With a simulated flasher, confirm Enter cannot answer a later prompt before
  that prompt appears, and Ctrl+C on the flash screen cannot kill a running
  image write. Prove that an unexpected PM0 UI exit does not terminate an active
  flash process before using that recovery claim for real devices.
  Confirm the BWM below-50% rejection in the host tests or if such a reading
  occurs naturally; do not drain the battery for this check. After any real
  flash, verify a live `hw version`,
  `hw status`, and a working command; a process exit code alone is insufficient.

## Updates and AppStore gate

### 0.1.26 Bluetooth reconnect checks

- [ ] On a reviewed 0.1.26 package, connect each module for the first time and confirm the live hardware check completes before its endpoint is remembered. Record BlueShark Classic and PM5/BWM BLE results separately.
- [ ] With exactly one verified module saved, restart PM0 and use **Connections → Connect Bluetooth**. Confirm a working saved module reconnects without a fresh scan or new pairing-code request. Record actual elapsed time; the eight-second timeout is for the client identity check, not the whole setup process.
- [ ] Turn that module off and retry. Confirm PM0 falls back to discovery and does not report a connected device from the saved address alone.
- [ ] With both verified modules saved and powered nearby, confirm the fresh scan and chooser identify the intended family. Select each in turn and verify the live identity response.
- [ ] On a connection failure, check **R** retry, **S** automatic setup, **Enter** masked code input and **Esc** return. On success, **Enter** must open Console on the verified endpoint.
- [ ] Cancel during reconnect and during discovery. Confirm no late result becomes selected or saved. Confirm the current bounded worker ends before another setup starts.

### Existing release checks

- [x] Resolve `master`, latest stable, and any published prerelease to exact
  upstream commits. If no prerelease exists, show that state clearly. On the
  stock Cardputer Zero, `pm0-update --check` resolved master to
  `7c53d465498beaead1ce0bf901bb8d2ae577e29e`, stable `v4.23346` to
  `dc0110c29d320e04b37ea436ee2924901407ae72`, and reported
  `No upstream prerelease is published` for prerelease (2026-12-14 UTC).
- [ ] Confirm each channel's bundle manifest reports the actual theremin stream
  capability; stable `v4.23346` must not claim the embedded adaptation.
- [ ] Confirm stable `v4.23346` reports its missing BWM image and standalone PM5
  FPGA resource, declines guided BWM upgrade, and does not claim either
  post-flash component verified. Confirm master includes both resources and
  keeps its separate battery-checked BWM action.
- [ ] With Cardputer networking unavailable, copy a locally supplied ARM64
  bundle and adjacent `.sha256` file into `~/Documents/PM0/updates/` or
  `~/Downloads` and stage it through **Updates → Import local bundle**. Repeat
  with a missing, altered, or differently named sidecar and confirm staging stops without an
  online lookup or active-client change. Stage a published bundle separately.
  Confirm archive and
  manifest hashes, client/catalog/firmware provenance, and all three firmware
  profiles. A bad hash or incompatible client must leave the active bundle
  unchanged. Activate a tested candidate and verify rollback.
- [ ] Compare catalog entries and `--fulltext`/`--markdown` output of the
  selected client to ensure every leaf command is accessible. Exercise
  representative commands from `hf`, `lf`, `hw`, `data`, `script`, and `pm5`.
  A command which requires unavailable hardware may still be present in the
  catalog, but its limitation must be shown accurately.
- [ ] Run the official Cardputer Zero packaging/preflight tool on the final
  ARM64 package; capture real device screenshots, a demonstration video,
  icon, description, and the required four-character share code.
- [ ] Review license and upstream attribution, package size, dependencies,
  the per-script notices recorded in [SCRIPTS.md](SCRIPTS.md), the independent
  PM0 mark, public metadata, and device test evidence. Prepare the official
  AppStore submission only after RDV4.01 and PM5 pass physical acceptance.
