# Feature reference

This index covers every Home entry in PM0 0.1.26. Menu presence means the interface path exists; it is not a claim that every upstream operation, device family, or transport has passed acceptance. The selected client, its resources, firmware compatibility, and hardware determine runtime availability.

Source preview 0.1.26 first tries a short reconnect when one verified Bluetooth module is saved, then falls back to fresh discovery. Its result screen adds **R** to retry, **S** to scan again and **Enter** to open Console after verification. See the [connection guide](Connections.md) for pairing-code entry and both-device selection.

## Home menu

| Entry | Purpose and boundary | Read next |
| --- | --- | --- |
| **Connections** | Choose a candidate or explicit endpoint, inspect USB access, set up Bluetooth, or return offline. Names and descriptors are not live model proof. | [Connections](Connections.md) |
| **All commands** | Search exact command paths and help from the installed bundle, plus indexed scripts. Library-only entries remain identifiable. | [Commands and catalog](Commands-and-catalog.md) |
| **Console** | Persistent upstream terminal with editing, completion, history and scrollback. Exact command names/arguments are retained. | [Controls](Controls.md#console) |
| **Key activity** | Presents recognized upstream progress and reported results. It does not make an unrecognized output format or incomplete operation successful. The raw console remains available. | [Coverage boundaries](Commands-and-catalog.md#coverage-boundaries) |
| **Field workflows** | Smaller set of editable task guides, distinct from the complete command catalog. Availability follows the selected client's commands. | [RaspyJack comparison](../RASPYJACK.md) |
| **APDU explorer** | Command/response interface for a compatible ISO14443-4 session. Response status and displayed bytes must be interpreted in their actual application context. | [Status and limitations](Status-and-limitations.md) |
| **Tag notebook** | Saves explicit local observations and associated metadata. An identifier or saved observation is not proof of complete card contents. | [Files and privacy](Files-and-privacy.md) |
| **Saved cards** | Finds supported saved files and offers bounded raw views/exports. Length and layout checks do not establish credential interpretation. | [Files and privacy](Files-and-privacy.md) |
| **Quick actions** | Shortcuts to a small set of upstream hardware/inspection actions. These are real client operations when selected. | [Connections](Connections.md#usb) |
| **Flash device** | Device/component-specific review, preflight, write supervision and post-update verification. Requires the documented recovery and transport conditions. | [Firmware and recovery](Firmware-and-recovery.md) |
| **Updates** | Upstream channel selection, bundle staging, local import, activation and client rollback. Device firmware is separate. | [Offline use and updates](Offline-use-and-updates.md) |
| **Files** | Workspace and upstream-log browsing with supported previews. Private content is not automatically redacted. | [Files and privacy](Files-and-privacy.md) |
| **Themes** | Five persistent palettes, with Terminal Green as default. | [Visual theme comparison](Visual-tour.md#five-color-themes) |
| **Raw console capture** | Explicitly starts/stops a bounded raw terminal recording. Existing upstream logs are separate. | [Files and privacy](Files-and-privacy.md#browse-and-export-deliberately) |
| **System check** | Local client/bundle, USB-access and controller-readiness report without opening a Proxmark session. | [Troubleshooting](Troubleshooting.md#local-diagnostic-commands) |
| **Help & controls** | Offline keyboard/navigation reference; contextual ? help is also available on supported menus. | [Controls](Controls.md) |

## What “offline” means

There are two different questions:

1. **Does the operation need Internet access?** Local catalog/help, prepared client resources, file viewing, and local device links do not inherently need Internet. Downloads and some upstream scripts do.
2. **Does the operation need a connected Proxmark?** The upstream catalog's offline flag addresses this question. The audited bundle marks 381 commands usable without a device and 760 requiring one. It does not certify that every script has all of its local inputs or dependencies.

Choose **Connections → Use offline console** to remove the selected endpoint. Preparing a bundle and dependencies before travel is covered in [Getting started](Getting-started.md#prepare-before-going-offline).

## Interpreting evidence

| Evidence | What it establishes | What still needs checking |
| --- | --- | --- |
| Command listed with help | The selected catalog contains that entry. | Correct inputs, dependencies, compatible hardware, successful execution. |
| File hashes match | Files agree with their declared expected hashes. | Trusted provenance and runtime behavior. |
| Bluetooth candidate appears | A radio was observed or explicitly remembered. | Correct physical device, usable transport and live identity. |
| USB port is accessible | The current process can read/write the device node. | Successful protocol communication and model/firmware match. |
| Updater process exits successfully | The process reported completion. | Required live post-update version and hardware checks. |
| Unit tests or CI pass | The tested software properties passed in that environment. | Physical keyboard, radio, power, flashing and recovery acceptance. |

The [acceptance record](../ACCEPTANCE.md) and [status page](Status-and-limitations.md) are the release-readiness references.
