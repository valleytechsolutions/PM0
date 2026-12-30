# Troubleshooting

Start with **Home → System check**. It inspects local installation, selected bundle, USB access counts, and Bluetooth controller state without connecting to a Proxmark, scanning nearby devices, pairing, or writing firmware.

## Local diagnostic commands

Run these in the Cardputer's Linux shell:

```sh
pm0-doctor
pm0-doctor --json
pm0-doctor --verify-bundle
```

The first two are quick readiness reports. The third verifies every declared local bundle file hash and may take longer. `--no-radio` skips even the local Bluetooth controller query. The report omits paths, device IDs, pairing codes, and session logs.

To save a new private JSON file in an existing writable directory:

```sh
pm0-doctor --json --output /path/to/new-pm0-report.json
```

Existing files are never overwritten. A ready report does not prove that a command, Bluetooth connection, or firmware operation works.

## Common symptoms

| Symptom | Check |
| --- | --- |
| `hw: command not found` | You are in the Linux shell. Open PM0 Console before entering `hw version`. |
| `&` causes a Bash syntax error | A Windows PowerShell command was pasted into PuTTY/Linux. Run the command in its named shell; Windows paths are not Cardputer paths. |
| Package file cannot be found or is unsupported | Confirm the complete `.deb` and checksum were transferred, then run the checksum from their directory. A filename in a Windows folder is not a file on the Cardputer. |
| Only the final few `help` lines appear | Scroll upward with Fn+Up or Fn+L. Fn+Down scrolls newer output; Fn+N returns live. |
| Catalog works but client is missing | A catalog or UI-only package may be installed without a usable ARM64 bundle. Import the complete verified bundle. |
| USB lights are on but no candidate appears | Check Host mode, data-capable cable, external Cardputer power, and the device's actual enumeration. Lighting alone does not prove a data connection. |
| USB candidate is inaccessible | Use Connections → I, reload the installed udev rules, and reconnect USB. Inspect the current user's serial-device group membership; do not run the whole app as root to hide a permissions issue. |
| Device is busy or probes time out | Exit other Proxmark clients, including a second PM0 instance, before reconnecting. |
| Capabilities or firmware mismatch | Select the correct client/bundle for the device. An older RDV4 migration needs the separately verified legacy path; a mismatch is not permission to bypass it. |
| Local import is absent | Use the exact bundle filename, matching adjacent `.sha256`, and one of the local picker directories; press R to refresh. |
| Update check succeeds but no bundle downloads | The upstream commit may be newer than the available PM0 bundle, or no public bundle may have passed publication gates. |
| Script is indexed but will not execute | Check library-only classification, full help, dependencies, generated libraries, required files, and platform-specific tools. The catalog is an inventory. |

## Bluetooth failures

1. Confirm the Cardputer radio and the module's actual radio are on.
2. Keep the two devices close and disconnect another host that may already own the link.
3. Retry **Connect Bluetooth**. If several recognized modules appear, choose the intended physical device.
4. If the module is unnamed, use an explicit scan/selection; PM0 does not guess that a generic serial radio is a Proxmark.
5. Distinguish discovery, pairing, transport connection, and live hardware verification. Failure at any stage must not be reported as Connected.
6. For a changed PIN/passkey, use the retry form with the module's actual value. A failure before the PIN prompt may be a radio/name-page issue rather than a wrong PIN.

The currently tested BlueShark fails before PIN entry with a Page Timeout and unresolved name response. Its settings-reset attempt stopped partway and is not a verified reset. Repeating default PINs is not an established fix. See [Connections](Connections.md) for the current scope; Proxmark 5/BWM has not yet completed acceptance.

Esc during automatic setup requests cancellation after the active scan/check returns. A pairing that already finished can remain in the operating system's bond list even when PM0 does not save an endpoint.

## Reports and sensitive output

Include PM0 version, upstream SHA/channel, OS and architecture, device family, transport, the screen involved, expected behavior, and the actual error. The identifier-free diagnostic report is a useful starting point.

Raw console output, captures, notebook entries, upstream logs, and Bluetooth status can contain identifiers, keys, card data, or passkeys. Review them before posting. Do not publish passwords, full device serials/MAC addresses, private network details, or card data. Keep required detailed evidence privately and provide a redacted reproduction.

For any failed image write, preserve power and follow the current recovery instructions in [Firmware and recovery](Firmware-and-recovery.md); do not treat a UI restart as proof of successful recovery.
