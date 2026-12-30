# Architecture and design boundaries

PM0 is a Python interface around a separately built, source-pinned RRG client. Keeping those layers distinct allows the command catalog, executable, scripts, resources, and firmware images to be tracked to one reviewed upstream bundle. The interface is not a reimplementation of every Proxmark protocol.

```mermaid
flowchart TD
    Launcher[APPLaunch] --> UI[PM0 interface]
    Keyboard[Cardputer keyboard] --> UI
    UI --> Display[320 x 170 display renderer]
    UI --> Catalog[Local command and script catalog]
    UI --> PTY[Persistent terminal session]
    PTY --> Client[Pinned RRG client]
    Client --> Endpoint[Selected USB or wireless endpoint]
    Client --> Graphics[Local graphics bridge]
    Graphics --> UI
    UI --> Bundles[Bundle staging and selection]
    Bundles --> Catalog
    Bundles --> Client
    UI --> Checks[Local readiness and coverage checks]
```

## Interface and process lifetime

`pm0/__main__.py` owns the display/input loop. `app.py` interprets keys, renders screens, handles worker results, and manages transitions. Rendering itself does not issue hardware commands. `keys.py` translates physical input; `controls.py` contains the in-app help text; `theme.py` stores appearance preferences.

`terminal.py` supplies a persistent pseudo-terminal so the upstream client can use interactive editing, completion, prompts, and control characters. Terminal display state and scrollback are separate from the running process. Esc can leave the Console screen while the session remains available. Closing a screen is not evidence that an upstream operation has finished.

Ordinary background work returns results through the app queue. Automatic Bluetooth cancellation discards late results after the current operation returns. The write supervisor has a different lifetime: a firmware write must not be terminated merely because the UI closes.

## Catalog and selected bundle

`catalog.py` parses help exported by the exact client and inventories scripts. Cached catalogs avoid requiring network access for help. Reconciliation can expose script files omitted by an older cache without rewriting the installed bundle. Library-only entries remain visible but are not offered as standalone programs.

`catalog_audit.py` compares cached inventory, saved help exports, and scoped hashes. It does not execute commands or authenticate how external reference exports were produced. `diagnostics.py` checks local readiness and optionally every declared bundle hash; it does not prove a transport or firmware operation.

`releases.py` resolves upstream channels. `updater.py` stages verified archives and selects exact bundle versions. `pm0-manifest.json` records the source, resources, profiles, adaptations, and file hashes. A checksum establishes consistency with its supplied expected value; trusted provenance remains a separate concern.

## Client selection and overrides

The normal search order starts with an explicit `PM0_PM3_BIN` override (legacy name `PMZERO_PM3_BIN`), then the selected user bundle, system bundle, legacy installation paths, and a `proxmark3` executable on PATH. An invalid explicit override does not silently select another client. Overrides are intended for development; they can detach the executable from the selected bundle's resources. System check reports a client/bundle mismatch.

Use the direct client executable, not an unrelated wrapper that changes permissions or selects different resources. Reproduce reported behavior with the pinned bundle before attributing it to PM0 or upstream.

## Transport and firmware boundaries

`backend.py` validates endpoints and inspects USB candidates. `connections.py` performs bounded discovery/setup and live identity checks. `ble_bridge.py` provides the optional local-only fallback for BWM BLE. A remembered address or advertised name is a candidate, not model proof.

`flash.py` constructs component-specific plans using identity, bundle, transport, and recovery evidence. `flash_process.py` owns detached write supervision and its private state. The UI presents review/progress and post-write verification. Firmware images are never chosen solely from a Bluetooth name or USB product string. The [firmware guide](Firmware-and-recovery.md) documents the supported paths and incomplete acceptance.

## Where to change and verify behavior

| Change | Owning area | Relevant evidence |
| --- | --- | --- |
| Key mapping or list navigation | `keys.py`, `app.py`, `controls.py` | Input tests plus native-size rendering and physical keyboard acceptance. |
| Help extraction or script metadata | `catalog.py`, `catalog_audit.py` | Saved-export fixtures and an exact-revision catalog audit. |
| Connection behavior | `backend.py`, `connections.py`, `ble_bridge.py` | Process/endpoint tests, then physical transport checks. |
| Bundle selection or packaging | `updater.py`, `releases.py`, `tools/build_deb.py` | Manifest/import tests and ARM64 package verification. |
| Firmware preflight or supervision | `flash.py`, `flash_process.py` | Failure-path tests and separate component-specific hardware evidence. |
| User instructions or imagery | `docs/wiki/`, `screenshots/`, `tools/render_preview.py` | Local links, image provenance, native-size inspection, and wiki rendering. |

The [development guide](Development.md) covers commands and publication checks. [Credits](Credits.md) records origins and licenses; [Status and limitations](Status-and-limitations.md) separates software evidence from hardware acceptance.
