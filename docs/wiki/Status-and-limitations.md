# Status and limitations

PM0 0.1.26 is source-preview work. The last recorded private Cardputer installation remains 0.1.25. The new reconnect interface and review fixes have host-test evidence but need a new package and physical acceptance. Public documentation and source availability do not mean the complete package is accepted for every target device or ready for Cardputer Zero AppStore submission.

## Recorded evidence

| Area | Evidence | Remaining limit |
| --- | --- | --- |
| Stock Cardputer Zero | Debian 13 ARM64 installation and on-device app/console use have been exercised. | New controls, every screen, all themes, suspend/resume, and the complete 0.1.25 flow still need final physical checks. |
| RDV4.01 USB main firmware | Guarded OS-only migration to RRG `c2bde38b30870ef98ef8bba6b6763f6b113b3d86`; successful flasher readback and matching live version/status. | Bootrom unchanged; complete on-screen flashing and later-update/recovery acceptance remain open. |
| RDV4 smartcard module | Original responding v4.42 restored using verified official `sim014.bin`. | Latest `sim024.bin` failed the post-update module-version check despite successful write/readback text; latest module update is not accepted. |
| BlueShark | Radio discovery and failure diagnostics collected; USB module-settings command attempted. | Pairing fails before PIN entry; name/page timeout unresolved. Settings routine stopped after the unacknowledged name command. Neither Bluetooth operation nor factory reset is verified. |
| Generic PM3 | Device/profile and USB paths exist. | Physical connection and flash acceptance pending. |
| Proxmark 5 / BWM | USB, direct BLE/network paths, pairing interface, optional local bridge, and guarded component-update checks exist. | Physical USB/Bluetooth/network/firmware acceptance pending. |
| Catalog at the pinned RRG revision | 1,141 exact commands; 130 scripts; no differences in supplied offline command/help exports; 132 scoped hashes match. | Inventory and help agreement do not prove command/script execution or hardware behavior. |
| Upstream channels | Exact source resolution and verified staging paths exist; master is default. | A new upstream revision requires a corresponding checked bundle and fresh audit; public bundle availability is gated. |

The detailed [acceptance record](../ACCEPTANCE.md) records dates, revisions, and remaining checks. Software tests, static dependency checks, and successful builds should be reported separately from physical results.

## Scope boundaries

PM0 preserves the selected RRG client's exact commands and offers a full local catalog plus a persistent console. Its guided menu is smaller than that catalog. Different upstream revisions, hardware models, optional resources, transports, and script dependencies have different capabilities.

RaspyJack's Proxmark interface ideas informed PM0. Its PN532, nfcpy, ST25R3916, and Chameleon Ultra drivers are not PM0 transports. PM0 does not claim every RaspyJack screen sequence, Flipper file conversion, or hardware feature. The [comparison](../RASPYJACK.md) lists those distinctions.

## Public release readiness

A full public ARM64 bundle and AppStore submission remain blocked on complete target-device acceptance and the unresolved redistribution review for nine upstream files with restrictive-use notices. A source build is not an assurance that redistribution of every bundled component has been cleared. Original authorship and notices remain retained; see [Credits](Credits.md).

The [review record](../REVIEW.md) lists the corrected code issues. [Store submission](Store-submission.md) separates a passing metadata check from final package validation, physical evidence and store acceptance. Demonstrations remain deferred; renderer previews do not replace the store's requested real-device video.
