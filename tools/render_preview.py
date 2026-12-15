#!/usr/bin/env python3
"""Render PM0 interface previews and AppStore screenshot assets on a host."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pm0.app import App


def main():
    out = ROOT / "build"
    out.mkdir(exist_ok=True)
    screenshots = ROOT / "screenshots"
    screenshots.mkdir(exist_ok=True)
    app = App(discover=lambda: [], client=False,
              config=out / "preview-connections.json",
              theme_file=out / "preview-settings.json",
              workspace=out / "preview-workspace")
    app.render().save(screenshots / "home.png")
    app.screen = "themes"
    app.render().save(screenshots / "themes.png")
    app.screen = "devices"
    app.render().save(out / "preview-devices.png")
    app.screen = "updates"
    app.render().save(out / "preview-updates.png")
    app.screen = "home"
    app._open_controls()
    app.render().save(screenshots / "controls.png")
    app.close()
    print(out)


if __name__ == "__main__":
    main()
