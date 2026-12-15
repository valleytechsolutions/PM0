# Offline use and updates

PM0's installed client, catalog, command help, themes, file viewers, and supported offline commands work without Internet access. USB and Bluetooth communication also work without an Internet service once the local device and radio are ready. A TCP/UDP endpoint still needs its local network.

Obtaining a new upstream revision requires Internet access somewhere: either the Cardputer or another computer that can transfer a verified bundle.

## Prepare before going offline

1. Install a complete PM0 package with its matching ARM64 upstream bundle.
2. Resolve Debian dependencies while a package source is available, or prepare their matching offline package files.
3. Run **System check** and open the catalog and Console while disconnected from the network.
4. Keep the current package, its checksum, a known working client/firmware bundle, and any required recovery instructions.
5. If an update is planned, transfer the complete candidate archive and its adjacent SHA-256 sidecar before leaving.

A source ZIP, a UI-only package, or a catalog alone cannot replace the compiled upstream client. Some upstream operations also need user-provided local files; PM0 does not download those automatically.

## Update layers

| Layer | How it changes |
| --- | --- |
| PM0 interface and documentation | Install a new PM0 Debian package. |
| Selected RRG client, help, scripts, and firmware resources | Stage and activate an exact-SHA upstream bundle in Updates. |
| Proxmark main OS or bootrom | Separate guided device-flash action with live preflight. |
| RDV4 smartcard or PM5 BWM module | Separate module-specific update and verification. |

Selecting or rolling back a client does not restore firmware on the Proxmark.

## Online upstream channels

**Updates → Channel** cycles through **master**, **stable**, and **prerelease**. Master is the default. Channel checks resolve the upstream reference to an exact commit; a prerelease channel reports when none is published.

**Check + stage** obtains a matching published PM0 bundle, verifies its archive and manifest, and stages it. It does not flash a device or immediately replace the active client. Upstream commits can exist before a compatible PM0 bundle is available. The current public source preview has no accepted public binary release; a missing bundle is an actionable state, not permission to use an unrelated archive.

The shell equivalents include:

```sh
pm0-update --status
pm0-update --check --channel master
```

An upstream check requires network access. It only resolves the selected source reference.

## Import a bundle offline

1. Copy `pm0-bundle-<40-character-upstream-sha>-arm64.tar.gz` and the adjacent file with the same name plus `.sha256` to `~/Documents/PM0/updates/` or `~/Downloads/`.
2. Open **Updates → Import local bundle**.
3. Select the archive. PM0 checks the checksum sidecar, manifest, architecture, declared resources, and file hashes before staging.
4. Choose **Activate staged**. Prefer a live compatibility check with the intended device. An explicit offline selection does not prove device compatibility.
5. Confirm the active upstream revision and browse its help before using it.

A local checksum detects mismatch or corruption against that supplied checksum; it does not independently establish the publisher's identity. Obtain both files through a trusted channel.

The equivalent staging command is:

```sh
pm0-update --bundle /path/to/pm0-bundle-<sha>-arm64.tar.gz
```

Staging preserves the active client on failure. Activating changes the client selection only. **Rollback previous**, or `pm0-update --rollback`, selects the previous available client; it does not undo a completed device write.

## Documentation offline

The Debian package installs its README at `/usr/share/doc/pm0/README.md` and the wiki source pages, credits, and detailed audit/acceptance documents at `/usr/share/doc/pm0/guide/`. Relative links work in a local Markdown viewer. On-device **Help & controls** covers navigation without opening a browser. External project links still need a network unless their pages have been saved locally.

Before device firmware changes, read [Firmware and recovery](Firmware-and-recovery.md). For a failed bundle check or missing client, use [Troubleshooting](Troubleshooting.md).
