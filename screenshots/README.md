# PM0 image inventory

These are lossless native-resolution application previews. The full illustrated guide is [Visual tour](../docs/wiki/Visual-tour.md). Screenshots use PM0 0.1.25's renderer with the Cardputer's DejaVu fonts and an isolated home/workspace. No live hardware connection, captured card data, private endpoint, or credential is used.

| Images | Source state |
| --- | --- |
| `home.png`, `home-tools.png` | First and last Home pages, offline. |
| `controls.png` | Built-in controls overlay. |
| `connections.png` | Connection actions with an empty candidate list. |
| `commands.png`, `command-help.png` | Saved `hw` search and `hw version` help from the reviewed upstream catalog; no execution. |
| `console.png` | Clearly labelled illustrative terminal content. |
| `updates.png`, `local-bundles.png` | Update controls and an empty local import picker. |
| `files.png` | One generated, harmless example text file. |
| `system-check.png` | Explicit diagnostic sample, not a real machine report. |
| `themes.png`, `theme-*.png` | Theme selector and each of the five palettes. |

[previews.json](previews.json) records app version, 320 × 170 dimensions, source-catalog checksum, image descriptions and SHA-256 values. The catalog used for this image set is the reviewed RRG `c2bde38b30870ef98ef8bba6b6763f6b113b3d86` bundle. Screenshots show UI state; hardware acceptance is recorded separately.

## Regenerate

On a Linux development machine with Pillow and the Cardputer-compatible DejaVu fonts:

```sh
python3 tools/render_preview.py \
  --catalog /path/to/selected-bundle/pm0-catalog.json \
  --out screenshots
```

The catalog argument reads an existing JSON file and script metadata; it never runs the client. Omit it for menu-only previews. The generator uses temporary settings/workspace paths and never opens a framebuffer, keyboard, serial device, or Bluetooth session. Use a reviewed catalog as input and inspect every resulting image before publishing. Some help text is inherited from the selected RRG catalog and remains credited to upstream.

Keep PNGs at native size to preserve screen fidelity. Regenerate from the application rather than painting over a screenshot or enlarging text artificially. On a host without the target fonts, the fallback font can produce different spacing; such output is useful for local debugging but should not replace target-font documentation images.

## Logo assets

- [SVG master](../packaging/icon.svg): scalable black and gold PM0 crown.
- [4096-pixel PNG](../packaging/icon-4096.png): high-resolution raster export.
- [Launcher icon](../packaging/icon.png): packaged app icon.

The crown is a distinct PM0 mark, not an RRG logo or endorsement. Original project credits and license distinctions are in [NOTICE](../NOTICE.md) and [CREDITS](../docs/CREDITS.md).
