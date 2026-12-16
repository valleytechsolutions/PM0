# Development

PM0 is a Python interface around a pinned RRG client, with a Debian package and Cardputer display/keyboard integration. The current feature branch is a source preview; hardware acceptance and upstream redistribution review remain separate from passing software tests.

## Source layout

| Path | Responsibility |
| --- | --- |
| `pm0/app.py`, `display.py`, `keys.py`, `controls.py` | Interface, rendering, input, and local controls reference. |
| `pm0/backend.py`, `terminal.py` | Upstream process and interactive terminal integration. |
| `pm0/catalog.py`, `catalog_audit.py` | Exact command/help indexing and read-only coverage audit. |
| `pm0/connections.py`, `ble_bridge.py` | Endpoint discovery, pairing/setup, and optional local BLE bridge. |
| `pm0/diagnostics.py` | Identifier-free local readiness and optional bundle hash checks. |
| `pm0/updater.py`, `releases.py` | Exact-SHA upstream resolution, bundle checks, staging, activation, rollback. |
| `pm0/flash.py`, `flash_process.py` | Device-specific preflight, supervised writes, and verification. |
| `patches/` | Checked bundle adaptations; original upstream sources remain attributable. |
| `vendor/` | Retained third-party source and license provenance. |
| `packaging/`, `tools/` | Launcher assets, Debian packaging, source-notice gates, previews, and verification. |
| `docs/wiki/` | Canonical Markdown guide mirrored to the GitHub wiki and installed offline. |
| `tests/` | Host tests with simulated process, filesystem, device, and interface boundaries. |

## Local checks

From a source checkout with the required Python dependencies:

```sh
python3 -m unittest discover -s tests -v
python3 -m compileall -q pm0 patches tools tests
```

Some platform-specific tests skip on non-Linux hosts. A passing host suite is not equivalent to an ARM64 package check or physical acceptance. Inspect the actual test summary rather than quoting an older count.

Use the catalog audit described in [Commands and catalog](Commands-and-catalog.md), and `pm0-doctor --verify-bundle` on an installed system. These checks do not need RF operations.

## Package a verified bundle

The complete package is built on ARM64 Debian with the required packaging tools:

```sh
python3 tools/build_deb.py --compression gzip \
  --bundle /path/to/pm0-bundle-<upstream-sha>-arm64.tar.gz
```

The bundle has corresponding upstream source, manifest/file hashes, exact source revision, feature flags, firmware profiles, script inventory, and recorded local adaptations. Do not replace its client or firmware files after verification. A UI-only build is useful for interface work but is not a complete offline Proxmark package.

Debian runtime dependencies are declared by the package builder; linked-library dependencies are derived for the built binaries. Preserve the generated package metadata and verify it on the target OS before claiming installability.

## Documentation and attribution

The [architecture reference](Architecture.md) maps component ownership and process lifetimes. The [maintenance guide](Maintenance-and-support.md) provides the support/reporting checklist.

Update the user-facing guide with every changed control, dependency, transport restriction, or verification claim. Use relative `.md` links in `docs/wiki/` so the same files work in the source checkout and offline package. Wiki publication transforms those links without changing their meaning.

Credit an adaptation where it originates, retain required source headers/licenses, and update [CREDITS](../CREDITS.md) and [NOTICE](../../NOTICE.md). Record exact upstream commits and archive hashes when importing code. Do not label interface inspiration as copied source or describe indexed commands as runtime acceptance.

The [RaspyJack comparison](../RASPYJACK.md) covers the interface mapping. Its separate hardware drivers are not bundled PM0 transports.

## Images and wiki publication

1. Regenerate screen previews on Linux with the target fonts and a reviewed saved catalog:

   ```sh
   python3 tools/render_preview.py --catalog /path/to/bundle/pm0-catalog.json --out screenshots
   ```

2. Inspect all PNGs at native size. Keep sample content labelled, omit private data, and update the [visual tour](Visual-tour.md). The [image inventory](../../screenshots/README.md) explains the metadata and logo sources.
3. Run the documentation preparation checks. The output must be a separate directory, such as a local clone of the project's wiki:

   ```sh
   python3 tools/prepare_wiki.py --out /path/to/PM0.wiki
   ```

4. Review the output diff. Local page links become wiki page names, supporting documents link to the source branch, and image links point to repository image assets. Inline and fenced code examples remain literal. Publish source images before the wiki pages that embed them.
5. Verify the live wiki's images, captions, and navigation after pushing the reviewed pages. Preserve human authorship and keep private build/acceptance records outside both public repositories.

Documentation updates do not alter an already installed package. The next package build copies the updated guide and screenshots, and the package verifier checks their exact inventory and hashes. A documentation-only commit can retain the current application version while having a different source commit.

## Publication gates

The CI publication path requires both hardware acceptance and a cleared upstream redistribution review. Nine files in the reviewed RRG source contain restrictive-use notices. The source-notice tool records their exact paths and hashes and blocks public bundled publication while matches remain unresolved. The optional legacy probe has a separate corresponding-source/notice requirement.

Run a notice inventory on the exact upstream checkout:

```sh
python3 tools/audit_upstream_notices.py --source /path/to/upstream-checkout \
  --output /path/to/source-notice-report.json
```

The scan is an inventory, not a legal conclusion or a substitute for review. Do not remove original notices to make a gate pass.

A public PM0 source repository and wiki are not an AppStore submission or an accepted binary release. The [acceptance record](../ACCEPTANCE.md) and [status page](Status-and-limitations.md) identify the missing physical evidence.

## Useful issue reports

State the source version/commit, OS/architecture, selected upstream revision, device family and transport, exact observed failure, expected behavior, and whether it occurs without hardware. Include a small redacted log excerpt or identifier-free diagnostics when useful. Reproduce failures with the same pinned client before attributing an upstream behavior to the interface.
