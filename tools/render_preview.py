#!/usr/bin/env python3
"""Render documentation images from PM0 without devices, live sessions or user data."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pm0 import __version__
from pm0.app import App, MENU
from pm0.catalog import load_catalog
from pm0.terminal import TerminalScreen
from pm0.theme import THEMES


def render(out: Path, catalog_path: Path | None = None) -> dict:
    """Use an isolated home and fixed sample state; never start the upstream client."""
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    metadata = {"schema": 1, "pm0_version": __version__, "size": [320, 170],
                "method": "Actual PM0 renderer; isolated sample state; no device sessions",
                "images": {}}
    catalog = load_catalog(catalog_path, catalog_path.parent) if catalog_path else None
    if catalog_path:
        metadata["catalog_sha256"] = hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix="pm0-preview-") as temporary:
        home = Path(temporary)
        environment = {"HOME": str(home), "USERPROFILE": str(home),
                       "XDG_CONFIG_HOME": str(home / "config"),
                       "XDG_DATA_HOME": str(home / "data"),
                       "XDG_RUNTIME_DIR": str(home / "runtime")}
        with patch.dict(os.environ, environment), patch("pm0.updater.status", return_value="Current: sample bundle (preview)"):
            workspace = home / "PM0"
            workspace.mkdir()
            (workspace / "example-notes.txt").write_text(
                "Documentation sample only.\nNo captured card or device data.\n", encoding="utf-8")
            app = App(discover=lambda: [], client=False, config=home / "config/connections.json",
                      theme_file=home / "config/settings.json", workspace=workspace,
                      bundle_dirs=(home / "updates",))

            def save(name: str, description: str) -> None:
                target = out / f"{name}.png"
                app.render().save(target)
                metadata["images"][target.name] = {
                    "description": description, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()}

            try:
                app.theme = THEMES[0]
                app._screen("home")
                save("home", "Default home menu; offline, no selected device")
                app.menu_index = MENU.index("System check")
                save("home-tools", "Last home page with System check and Help & controls")
                app.menu_index = 0
                app._open_controls()
                save("controls", "Built-in controls reference")
                app.controls_lines = None
                app._screen("devices")
                save("connections", "Connection actions with no discovered or remembered devices")
                app._screen("updates")
                save("updates", "Illustrative client selection; no local bundle status read or online check performed")
                app._screen("bundle_picker")
                save("local-bundles", "Empty offline import folder; no bundle staged")
                app._screen("files")
                save("files", "Isolated workspace with one harmless example text file")
                app._screen("console")
                app.terminal_screen = TerminalScreen(cols=48, rows=8)
                app.terminal_screen.feed(
                    "Documentation preview\r\nNo live client or device session.\r\n"
                    "\r\nType commands in the real console.\r\n"
                    "Fn+Up/Down scrolls output.\r\n[offline] pm3 --> ")
                save("console", "Illustrative terminal text; no command was executed")
                app._show_output("System check", "Documentation sample\nPM0 " + __version__ +
                                 "\nClient: missing\nBundle: missing\nUSB: 0 candidates\n"
                                 "Bluetooth: not checked\nRun System check for actual results.")
                save("system-check", "Illustrative diagnostic display; not a machine health report")
                if catalog:
                    app.catalog = catalog
                    app.catalog_query = "hw"
                    app._apply_catalog_query()
                    app._screen("catalog")
                    save("commands", "Hardware-command search from the supplied saved upstream catalog")
                    app.selected_command = catalog.get("hw version")
                    if app.selected_command is None:
                        raise ValueError("Saved catalog lacks hw version; cannot render its help")
                    app._screen("catalog_detail")
                    save("command-help", "Actual saved hw version help; command not executed")
                app._screen("themes")
                save("themes", "All five available themes")
                for theme in THEMES:
                    app.theme = theme
                    app._screen("home")
                    save("theme-" + theme.key, theme.name + " home preview")
            finally:
                app.close()
    (out / "previews.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "screenshots")
    parser.add_argument("--catalog", type=Path, help="Saved pm0-catalog.json; adds catalog/help images without executing a client")
    args = parser.parse_args()
    metadata = render(args.out, args.catalog)
    print(f"Rendered {len(metadata['images'])} images in {args.out}")


if __name__ == "__main__":
    main()
