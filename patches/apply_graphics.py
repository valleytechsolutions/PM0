#!/usr/bin/env python3
"""Install the PM0 headless graphics hook into an isolated upstream checkout.

This is deliberately a checked replacement rather than a fuzzy patch: an
upstream GUI API change must fail the bundle build instead of silently dropping
graph or image support.
"""

from pathlib import Path
import re
import shutil
import sys


HERE = Path(__file__).resolve().parent


def apply(source_root: Path) -> Path:
    root = Path(source_root)
    header = root / "client/src/proxgui.h"
    graph = root / "client/src/graph.h"
    dummy = root / "client/src/guidummy.cpp"
    makefile = root / "client/Makefile"
    if not all(path.is_file() for path in (header, graph, dummy, makefile)):
        raise RuntimeError("Incomplete upstream client source tree")
    api = header.read_text(encoding="utf-8", errors="replace")
    graph_api = graph.read_text(encoding="utf-8", errors="replace")
    build = makefile.read_text(encoding="utf-8", errors="replace")
    required = (
        r"void\s+ShowGraphWindow\s*\(void\)",
        r"void\s+ShowPictureWindow\s*\(const char\s*\*title,\s*uint8_t\s*\*data,\s*int\s+len\)",
        r"void\s+ShowBase64PictureWindow\s*\(const char\s*\*title,\s*char\s*\*b64\)",
        r"void\s+InitGraphics\s*\(int\s+argc,\s*char\s*\*\*argv,\s*char\s*\*script_cmds_file,\s*char\s*\*script_cmd,\s*bool\s+stayInCommandLoop\)",
    )
    if any(re.search(pattern, api) is None for pattern in required):
        raise RuntimeError("Upstream graphics API changed; PM0 bridge needs review")
    for symbol in ("g_GraphBuffer", "g_GraphTraceLen", "g_useOverlays", "g_OverlayBuffer", "g_TempMarkers"):
        if symbol not in graph_api:
            raise RuntimeError(f"Upstream graph symbol changed: {symbol}")
    if "guidummy.cpp" not in build:
        raise RuntimeError("Upstream headless build no longer selects guidummy.cpp")
    original = dummy.read_text(encoding="utf-8", errors="replace")
    if "GUI dummy file" not in original and "PM0 framebuffer bridge" not in original:
        raise RuntimeError("Upstream guidummy.cpp changed; manual review required")
    shutil.copy2(HERE / "guidummy_pm0.cpp", dummy)
    return dummy


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("Usage: apply_graphics.py <upstream-checkout>", file=sys.stderr)
        return 2
    try:
        print(apply(Path(argv[1])))
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"PM0 graphics bridge not applied: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
