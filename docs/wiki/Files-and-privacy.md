# Files, settings and privacy

PM0 keeps application settings, upstream client bundles, and research files in separate locations. The following are default paths for the logged-in user. They identify places to inspect or back up; they are not instructions to delete files while a session is running.

![File browser with an isolated example notes file](../../screenshots/files.png)

## Storage map

| Default location | Contents and handling |
| --- | --- |
| `~/.config/pm0/settings.json` | Selected theme. |
| `~/.config/pm0/connections.json` | Explicitly saved endpoints; can identify devices or network services. |
| `~/.config/pm0/bluetooth-verified.json` | Previously verified Bluetooth endpoints used for recognition. Pairing codes are not saved here. |
| `~/Documents/PM0/` | Client working directory and PM0 workspace. Commands may create files here. |
| `~/Documents/PM0/captures/` | Explicit raw console captures, which can contain everything printed by the client. |
| `~/Documents/PM0/tags/records.json` | Local notebook records; treat as private research data. |
| `~/Documents/PM0/exports/` | Explicit exports with checksum sidecars. A checksum does not anonymize a file. |
| `~/Documents/PM0/updates/` and `~/Downloads/` | Folders searched by the offline bundle picker. |
| `~/.proxmark3/` | Upstream preferences and data; its configured dump location can differ. |
| `~/.proxmark3/logs/` | Upstream client logs, available through Files → L. |
| `~/.local/share/pm0/client/` | User-installed bundle versions, downloads, and selection links. |
| `~/.local/state/pm0/flash/` | Private supervised-flash state and events; do not move it during a write. |
| `/usr/share/APPLaunch/apps/pm0/` | System-installed PM0 source and embedded upstream bundle. |
| `/usr/share/doc/pm0/` | Installed README, notices, screenshots, and `guide/` documentation. |

`XDG_CONFIG_HOME` changes the configuration root. `XDG_DATA_HOME` changes the user bundle root. The workspace and flash-state paths above are separate; they do not automatically follow those two variables.

## Browse and export deliberately

1. Open **Files** to inspect the workspace, or **Saved cards** for supported files in known save directories.
2. Use Left/Right to page through long lists. Preview before exporting.
3. Check an exported file and its sidecar together. Viewers label raw data conservatively: plausible length or a matching identifier does not prove a complete read.
4. Review the file's contents before sharing it. Keep raw card data, keys, credentials, device addresses, and unrelated personal paths private.

Raw console capture is a separate explicit action. PM0 bounds a capture file to 32 MiB and stops recording at its limit. Stopping capture does not erase an existing file or redact what was already written. The upstream client can also produce its own logs.

## Back up and restore

1. Finish ordinary client operations and exit PM0. If a firmware write is active, keep power connected and follow its recovery/status instructions before doing maintenance.
2. Copy the configuration directory and research workspace to storage you control. Back up required upstream data and any custom dump directory separately.
3. Retain a known-working PM0 package and verified upstream bundle with their checksum files. Copying selection links alone does not copy bundle contents.
4. Verify the copied files before relying on the backup. Treat a backup as sensitive if its source contains sensitive data.
5. On a restored system, install dependencies and the application first, restore personal data deliberately, then run System check. Re-establish Bluetooth pairing through the operating system/application when needed; a remembered address is not a restored Bluetooth bond.

Client rollback does not restore data files, undo writes to a card, or restore device firmware. See [Offline use and updates](Offline-use-and-updates.md).

## Share a useful problem report

Start with `pm0-doctor --json --no-radio` when installation state is relevant. Its report omits paths, device identifiers, pairing codes, and session logs. Include PM0 version, source revision, OS/architecture, device family, transport, the expected result, and the observed error. A minimal redacted excerpt is more useful than an entire research directory.

Catalog audit reports list upstream command/script paths and hashes, not private session content. Raw upstream output is different: review it before publishing. The [maintenance guide](Maintenance-and-support.md) gives a repeatable support checklist.
