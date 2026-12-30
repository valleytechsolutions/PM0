# PM0 0.1.26 code and submission review

This review started from source commit `b7a75aa22e27fa43ccc2337419763e52a18c2644` and covers update selection, appearance settings, Bluetooth connection state, Debian packaging metadata, documentation and store readiness. The fixes below are included in the 0.1.26 source preview. This is a focused review, not an exhaustive audit of the upstream client or a replacement for physical acceptance.

## Findings and disposition

| Priority | Finding | Result |
| --- | --- | --- |
| P1 — release blocker | The reviewed main and legacy RRG source inventories contain nine restrictive-use notice paths. The current publication gate rejects those reports. | **Open.** Retain the notices and resolve redistribution review for the exact final inputs. Source availability does not settle this review. See [credits](CREDITS.md). |
| P1 — release blocker | The advertised target-device coverage has not passed the project's physical acceptance gate. BlueShark pairing is unresolved; PM5/BWM acceptance is pending. | **Open.** No new radio or device tests were performed for 0.1.26. See [acceptance](ACCEPTANCE.md). |
| P2 | System-client rollback removed the user-selected link before validating the fallback and did not verify fallback file hashes. A damaged system bundle could therefore replace a working selection. | **Fixed in `pm0/updater.py`.** Validate manifest and hashes first. Regression checks cover a damaged manifest, damaged client and valid fallback. |
| P2 | A valid JSON settings file with a list or object as its theme value raised `TypeError` during startup. | **Fixed in `pm0/theme.py`.** Invalid values fall back to Terminal Green without rewriting unrelated preferences. |
| P2 | Debian control metadata omitted `Installed-Size`, leaving package managers without PM0's payload-size estimate. | **Fixed in `tools/build_deb.py`.** Count the staged payload in KiB, exclude control data and count symlink entries without following their targets. The value is an estimate, not a free-space guarantee. |
| P2 | Store text described wireless links and guided updates without the limitations stated in the README. | **Fixed in `app-builder.json`.** Explicitly describe the development preview, matching bundle requirement and unresolved device checks. |
| P2 — submission evidence | No final 0.1.26 ARM64 package has been checked against the store's complete binary policy, and no first-release physical-device video is supplied. | **Open.** Metadata validation alone cannot satisfy these requirements. Demonstrations are deferred. |

## Bluetooth usability changes

1. **Connections → Connect Bluetooth**, or **C**, remains the primary action.
2. Exactly one verified saved endpoint receives a new live `hw version` check with an eight-second client timeout before discovery. This step does not submit a pairing code or treat a stored address as proof of connection.
3. A failed reconnect falls back to fresh discovery. With multiple saved endpoints, discovery runs before selection. Several nearby recognized products open the existing chooser.
4. BlueShark retains its Classic pairing path; PM5/BWM retains its BLE path and explicit passkey entry when required. The reconnect helper does not disable pairing, delete bonds or reset modules.
5. Failures offer **R** to retry, **S** to restart discovery, **Enter** for a code, and **Esc** to return. Failure before any code request now points to power/range/client checks.
6. A verified connection offers **Enter** directly into Console. Cancellation prevents late reconnect results from being saved or selected.

These changes simplify connection setup. They do not establish that the previously failing BlueShark radio now pairs, nor that PM5/BWM works on the target hardware. The [connection guide](wiki/Connections.md) documents the actual steps and remaining limits.

## Validation evidence

- The host suite completed **442 tests with 14 platform-specific skips** on the 0.1.26 candidate. The newly added regression checks passed; the skipped POSIX/PTY cases require the Linux CI run or an appropriate Linux test environment.
- The store listing passed the official metadata policy from `CardputerZero/packages` commit `e0f4ce5fba511e0463da0da5618d043054c25215`, with one advisory to add localized titles/summaries. Six screenshot files and the icon were checked by that policy.
- A search of that store revision found no existing `pm0` package directory or matching `PM00`/`PM-Zero` metadata. This is not a reservation and must be rechecked at submission time.
- The application version, project metadata and AppBuilder listing are synchronized at 0.1.26.
- The new connection success/failure screens were rendered privately with the target font family and inspected at 320 × 170. This checks text layout, not hardware connectivity.
- Existing screenshots remain labelled 0.1.25 renderer previews. No new image is presented as a hardware recording, and no demonstration is included in this review.

The commit's GitHub CI result is authoritative for its Linux test run; host success must not be relabelled as ARM64 package or physical-device validation. No 0.1.26 package was installed, no device firmware was written, and no AppStore submission was created by this review.

## Before store submission

Use the [store submission record](wiki/Store-submission.md) for the current official route and outstanding evidence. Do not publish an older package under the new version, substitute a UI-only package for the full offline client, or describe a draft source PR as an accepted store listing.
