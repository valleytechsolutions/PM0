# Store submission

**Status: not submitted.** PM0 0.1.26 is a public source preview. The listing metadata has passed a local run of the official store policy, but final package validation, redistribution review and physical acceptance remain incomplete. See the [code review](../REVIEW.md) and [status record](Status-and-limitations.md).

## Official route

The official CardputerZero ecosystem uses [AppBuilder](https://github.com/CardputerZero/AppBuilder) and the [CardputerZero/packages repository](https://github.com/CardputerZero/packages). The [AppBuilder quickstart](https://github.com/CardputerZero/AppBuilder/blob/d024caa7286f993d5b48e187a8c0c5dae2975d90/docs/QUICKSTART.md) describes CLI publishing and the developer portal.

A submission publishes an installable `.deb` as a release asset and opens a metadata pull request against the packages repository. Store CI checks the download and hash, Debian package, identity, version, installation paths and listing. A source-only PR in PM0 is a different review and does not install an application from the store.

The [first-release requirements](https://github.com/CardputerZero/AppBuilder/blob/d024caa7286f993d5b48e187a8c0c5dae2975d90/docs/APP_BUILDER_JSON.md) call for a short video of the application running on a real device for maintainer review. The existing renderer screenshots document the interface but do not satisfy that demonstration. Store submission and maintainer acceptance are separate states.

## Prepared listing

| Field | Current value |
| --- | --- |
| Application | PM-Zero |
| Package | `pm0` |
| Source preview | `0.1.26` |
| Requested share code | `PM00`, subject to uniqueness recheck |
| Maintainer | Valleytech Custom Solutions / `valleytechsolutions` |
| Categories | Security; Radio & Comms |
| Screenshots | Six native 320 × 170 PNG renderer previews |
| Branding | Distinct black and gold PM0 crown |
| License | GPL-3.0-only for PM0, with retained component notices and unresolved bundle review |
| Declared permissions | Network and additional hardware; the other five flags are false |

The machine-readable listing is [app-builder.json](../../app-builder.json). Its description now identifies the experimental wireless/update paths and does not claim complete device acceptance. The official policy check used packages commit `e0f4ce5fba511e0463da0da5618d043054c25215`; it returned no metadata errors and one localization advisory. This check did not validate a final binary or reserve the name/share code.

## Remaining evidence

1. Resolve the exact main and legacy bundle redistribution review. Preserve the original authorship, source archives and notices; see [Credits](Credits.md). The current notice gate remains closed.
2. Complete and record the target-device checks in [ACCEPTANCE.md](../ACCEPTANCE.md). In particular, BlueShark pairing and PM5/BWM links remain unverified; a successful host test or USB identity check does not close those items.
3. Review the final source commit, corresponding bundle and generated ARM64 package together. Record the package checksum and provenance and run the current official package preflight against those exact bytes.
4. Capture the first-release device demonstration when hardware testing is ready. Keep credentials and personal device identifiers out of it. Demonstrations are currently deferred.
5. Recheck the official requirements, package ownership, name, version and share-code availability. Keep the listing's limitations consistent with the evidence actually collected.
6. Create the official submission only once those inputs are ready; record its PR URL and validation result here. Record acceptance only after a maintainer merges the store PR.

No store PR, public binary asset or new authorization was created during the 0.1.26 source review. The existing public [PM0 source PR](https://github.com/valleytechsolutions/PM0/pull/1) remains a draft.
