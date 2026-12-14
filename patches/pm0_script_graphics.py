"""Show a saved PNG in PM0 when a script runs inside the handheld client.

Copyright (C) 2026 Valleytech Custom Solutions.
SPDX-License-Identifier: GPL-3.0-only
"""

from __future__ import annotations

import os
from pathlib import Path
import socket
import struct


MAX_FRAME = 16 * 1024 * 1024


def show_saved_image(path: str | Path, title: str) -> bool:
    """Return False outside PM0 so the upstream desktop viewer still runs."""
    endpoint = os.environ.get("PM0_GRAPH_SOCKET")
    if not endpoint:
        return False
    with Path(path).open("rb") as source:
        image = source.read(MAX_FRAME + 1)
    heading = title.encode("utf-8")
    payload = struct.pack("<H", len(heading)) + heading + image
    if len(heading) > 256 or len(payload) > MAX_FRAME:
        print(f"PM0 preview is too large; graph was saved to {path}")
        return True
    frame = struct.pack("<4sBBI", b"PM0G", 1, 2, len(payload)) + payload
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(3)
            connection.connect(endpoint)
            connection.sendall(frame)
        print(f"PM0 displayed graph saved to {path}")
    except OSError as exc:
        print(f"PM0 preview unavailable ({exc}); graph was saved to {path}")
    return True
