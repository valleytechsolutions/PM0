"""Readable Cardputer Zero palettes and persistent appearance settings."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class Theme:
    key: str
    name: str
    background: str
    panel: str
    selected: str
    accent: str
    text: str
    muted: str
    warning: str
    border: str


THEMES = (
    Theme("terminal-green", "Terminal Green", "#030803", "#102010", "#1B4025", "#65F28A", "#ECFFEE", "#A5C9AA", "#FFD27A", "#2C6940"),
    Theme("amber", "Amber CRT", "#100B04", "#261909", "#523314", "#FFBC52", "#FFF5E3", "#D1B695", "#FF8075", "#805421"),
    Theme("cyan", "Cyan Slate", "#08131A", "#152830", "#16414B", "#65E4DE", "#F0FAFA", "#A3C1C5", "#FFD079", "#2F6970"),
    Theme("violet", "Violet Night", "#110B1B", "#21182F", "#44305D", "#D0A3FF", "#FAF4FF", "#C6B1D4", "#FFC27A", "#70518A"),
    Theme("daylight", "Daylight", "#F6F3E9", "#E8E4D7", "#D1E6D3", "#12613D", "#15241E", "#425A4B", "#8A3A12", "#7A9880"),
)
DEFAULT_THEME = THEMES[0].key
BY_KEY = {theme.key: theme for theme in THEMES}


def settings_path() -> Path:
    root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return root / "pm0" / "settings.json"


def load_theme(path: Path | None = None) -> Theme:
    path = path or settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        key = data.get("theme") if isinstance(data, dict) else None
    except (OSError, ValueError):
        key = None
    if not isinstance(key, str):
        return BY_KEY[DEFAULT_THEME]
    return BY_KEY.get(key, BY_KEY[DEFAULT_THEME])


def save_theme(key: str, path: Path | None = None) -> Theme:
    if key not in BY_KEY:
        raise ValueError("Unknown PM0 theme")
    path = path or settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    try:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(existing, dict):
            data.update(existing)
    except (OSError, ValueError):
        pass
    data["theme"] = key
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)
    return BY_KEY[key]
