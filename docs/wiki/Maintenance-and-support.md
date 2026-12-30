# Maintenance and support

Use this checklist to keep a working offline installation and report failures with enough context to reproduce them. Run shell commands here in the **Cardputer's Linux shell**, not inside the Proxmark console.

## Establish the installed state

```sh
dpkg-query -W pm0
pm0-update --status
pm0-doctor --json --no-radio
```

The package version identifies the interface. The update status identifies the selected client and staged alternatives. The diagnostic report checks whether the executable matches the selected bundle. Keep all three distinctions in a support report; an app version alone cannot identify the device firmware.

For a full local bundle integrity check:

```sh
pm0-doctor --verify-bundle --no-radio
```

A successful hash check concerns files declared by the manifest, not physical hardware. The normal System check is quicker and reports when hashes were not checked. Useful bundle states include `missing`, `metadata_valid`, `verified`, and `invalid`. A client override can be available but differ from the selected bundle.

## Before travel or an update

1. Read the [current status](Status-and-limitations.md) for your device and transport.
2. Open the command catalog and local help, and check dependencies while package sources are available.
3. Preserve the currently working app package and client bundle with their checksums.
4. Back up settings and research files using [Files and privacy](Files-and-privacy.md).
5. Transfer any complete candidate bundle before leaving network access. Verify it before activation.
6. Keep device firmware changes separate from app/client updates. Prepare the appropriate recovery route before a write.

## Diagnose in layers

| Observation | Next useful check |
| --- | --- |
| PM0 will not appear in APPLaunch | Check package installation and the launcher entry; retain the exact installation error. |
| App opens but Console cannot start | Check client availability, bundle selection, architecture, and missing runtime libraries. |
| Catalog loads but a script fails | Inspect library-only status, required modules/tools, local input files, and exact upstream help. |
| USB device is listed but unavailable | Inspect access permissions and another process holding the port. |
| Bluetooth setup fails | Record the phase: scan, identification, pairing, transport, or live client verification. A PIN change cannot fix every earlier radio failure. |
| Selected client differs from firmware | Record both revisions and use the documented compatibility/update path. |
| Upstream update check finds no bundle | A source commit can exist before a matching PM0 bundle is published. Retain the working bundle. |

For actual connected-device identity, `hw version` and `hw status` belong in **PM0 Console**. Close other clients first. Do not replace a failed read-only check with a firmware write merely to obtain a result.

## Reporting template

```text
PM0 version and source commit:
OS and architecture:
Selected RRG revision:
Device family and transport:
Expected behavior:
Observed behavior and exact error:
Steps that reproduce it:
Does it occur without a device or Internet connection?:
Minimal redacted diagnostic/log excerpt:
```

Exclude pairing codes, Wi-Fi credentials, card data, personal device addresses, and unrelated paths. Do not attach an entire workspace or bundle unless a maintainer has identified a specific need and an appropriate private channel.

## Contributor completion checklist

1. Update controls/help and the relevant guide when behavior changes.
2. Run tests that cover the changed boundary; report platform skips accurately.
3. Regenerate affected images with isolated data and inspect them at 320 × 170.
4. Validate Markdown links and publish the matching wiki pages.
5. Preserve source attribution, licenses, and exact upstream provenance.
6. Distinguish source/CI evidence, package verification, installation, and physical acceptance in the change description.

See [Development](Development.md) for build and wiki commands and [Architecture](Architecture.md) for the owning modules.
