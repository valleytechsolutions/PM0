# Commands and catalog

PM0 obtains command names, summaries, and full help from the exact RRG client in the selected bundle. **All commands** searches this local catalog; **Console** accepts the same command text as that client in a terminal.

The catalog is available without Internet access. It is a description of one source revision and its build options, not a statement that every command works on every Proxmark model.

## What has been checked

A fresh offline audit of RRG revision `c2bde38b30870ef98ef8bba6b6763f6b113b3d86` found:

| Check | Result |
| --- | --- |
| Unique executable command paths | 1,141 |
| Script files | 130: 85 Lua, 40 Python, 5 CMD |
| Known library-only script entries | 8 |
| Upstream command metadata | 381 available without an attached device; 760 require a device; 0 unknown |
| Missing, extra, or duplicate command paths against the client exports | 0 |
| Missing full help or differing full-help content | 0 |
| Missing, extra, or duplicate script inventory entries | 0 |
| Manifest hashes checked for client, catalog, and indexed scripts | 132 matched |

Upstream `offline` command metadata means **without an attached Proxmark**, not a guarantee of **no Internet dependency**. A script or command may still need a network service, external tool, or local input file.

This compares inventory, help content, and selected file hashes. It does not execute the commands or scripts, prove a device operation, or verify a Bluetooth link. Counts must be recalculated for a different upstream revision. A full bundle audit covers more files than these scoped catalog checks.

## Browsing and running

| Search by command family | Read the selected command's help |
| --- | --- |
| ![Catalog filtered by hw](../../screenshots/commands.png) | ![Saved hw version help](../../screenshots/command-help.png) |

These previews read the reviewed bundle's saved catalog without executing a command. A filtered result count is different from the complete inventory above.

1. Open **All commands**.
2. Press **S** to search a command path, summary, or help text.
3. Use Up/Down for an entry and Left/Right for a five-entry page.
4. Press Enter to inspect the complete local help. Check required hardware, files, and arguments there.
5. For runnable entries, Enter prepares an editable command. Review it before execution.

For a basic offline check, open Console and enter `help`. For a selected device, `hw version` reports its live identity. These are Proxmark console commands; typing them at the Linux shell prompt produces a shell error.

Script filenames and extensions are preserved. Library-only entries explain their role without offering a misleading direct-run action. Other scripts are marked as indexed but unverified. The [script audit](../SCRIPTS.md) distinguishes source parsing, import availability, embedded engine checks, generated libraries, and device execution.

## Repeat a local audit

The installed package provides `pm0-catalog-audit`. From source, use `python3 -m pm0.catalog_audit` with the same arguments. Supply the exact selected bundle root:

```sh
pm0-catalog-audit --source /path/to/selected-bundle
```

This reads the catalog, script inventory, and manifest without running the client, opening a serial device, or contacting a network. Older cached catalogs are distinguished from PM0's current library classification.

To compare against two previously saved offline help exports from the intended client:

```sh
pm0-catalog-audit --source /path/to/selected-bundle \
  --markdown /path/to/client-markdown.txt \
  --fulltext /path/to/client-fulltext.txt \
  --strict --output /path/to/new-catalog-report.json
```

Use the client's `--markdown` and `--fulltext` export options without a device port to produce those reference files. Both exports must come from the same intended client. The report records their hashes but cannot authenticate which binary created them. Keep the report outside the selected bundle and input paths. Strict mode fails on errors, warnings, or an omitted reference comparison.

## Coverage boundaries

The workflow menu is a smaller set of interface guides. It is not the command inventory. RaspyJack informed the organization of some guides and saved-file screens; PM0 did not copy all RaspyJack drivers or its implementation. See the [feature comparison](../RASPYJACK.md) for the mapped scope.

Runtime availability can depend on the device model, firmware/client match, optional tools, locally supplied files, audio output, and transport. Cardputer Zero has no CUDA support. Some scripts are libraries, use additional tools, or have behavior that differs between stable and master. PM0 keeps the original console available so a guide is not required for every upstream command; this does not establish full physical feature parity.
