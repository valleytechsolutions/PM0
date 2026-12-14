"""Local graph and picture transport for the headless upstream GUI hooks.

The companion C++ hook sends bounded frames over a user-owned Unix socket.
The PM0 UI receives compact sample arrays and image bytes and renders them on
the Cardputer framebuffer. No network listener or root privilege is needed.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from io import BytesIO
import os
from pathlib import Path
from queue import Empty, Full, Queue
import socket
import stat
import struct
import sys
from threading import Thread

from PIL import Image, ImageDraw


MAGIC = b"PM0G"
VERSION = 1
HEADER = struct.Struct("<4sBBI")
MAX_FRAME = 16 * 1024 * 1024
TYPE_GRAPH, TYPE_PICTURE, TYPE_BASE64_PICTURE = 1, 2, 3
TYPE_CLEAR_PICTURES, TYPE_HIDE_PICTURES, TYPE_HIDE_GRAPH = 4, 5, 6


def default_socket_path() -> Path:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", Path.home() / ".cache"))
    return runtime / "pm0" / "graphics.sock"


@dataclass(frozen=True)
class Marker:
    position: int
    label: str


@dataclass(frozen=True)
class GraphData:
    samples: array
    overlay: array | None
    markers: tuple[Marker, ...]

    def render(self, width: int, height: int, *, start: int = 0, span: int | None = None,
               background: str = "#071008", trace: str = "#7dff94",
               overlay_color: str = "#f8c35c", marker_color: str = "#ff7070") -> Image.Image:
        if width < 1 or height < 1:
            raise ValueError("Graph dimensions must be positive")
        image = Image.new("RGB", (width, height), background)
        if not self.samples:
            return image
        start = max(0, min(start, len(self.samples) - 1))
        span = max(1, min(span or len(self.samples) - start, len(self.samples) - start))
        draw = ImageDraw.Draw(image)
        visible = self.samples[start:start + span]
        low, high = min(visible), max(visible)
        if low == high:
            low -= 1
            high += 1
        def y(value: int) -> int:
            return height - 1 - int((value - low) * (height - 1) / (high - low))

        for x in range(width):
            first = start + (x * span) // width
            last = start + max((x + 1) * span // width, (x * span) // width + 1)
            segment = self.samples[first:min(last, start + span)]
            if segment:
                draw.line((x, y(max(segment)), x, y(min(segment))), fill=trace)
            if self.overlay is not None and first < len(self.overlay):
                overlay_segment = self.overlay[first:min(last, start + span)]
                if overlay_segment:
                    draw.line((x, y(max(overlay_segment)), x, y(min(overlay_segment))), fill=overlay_color)
        for marker in self.markers:
            if start <= marker.position < start + span:
                x = min(width - 1, (marker.position - start) * width // span)
                draw.line((x, 0, x, height - 1), fill=marker_color)
                if marker.label:
                    draw.text((min(x + 2, width - 30), 2), marker.label[:8], fill=marker_color)
        return image


@dataclass(frozen=True)
class PictureData:
    title: str
    data: bytes

    def image(self) -> Image.Image:
        with Image.open(BytesIO(self.data)) as source:
            if source.width * source.height > 16_000_000:
                raise ValueError("Image is too large for the Cardputer Zero")
            source.load()
            return source.convert("RGB")


@dataclass(frozen=True)
class GraphicsEvent:
    kind: str  # graph | picture | clear_pictures | hide_pictures | hide_graph
    graph: GraphData | None = None
    picture: PictureData | None = None


def decode_frame(kind: int, payload: bytes) -> GraphicsEvent:
    if kind == TYPE_GRAPH:
        if len(payload) < 12:
            raise ValueError("Short graph frame")
        count, marker_count, flags = struct.unpack_from("<III", payload)
        if count > 1_280_000 or marker_count > 64 or flags & ~1:
            raise ValueError("Invalid graph dimensions")
        needed = 12 + count * 4 * (2 if flags & 1 else 1)
        if len(payload) < needed:
            raise ValueError("Truncated graph samples")
        samples = array("i")
        samples.frombytes(payload[12:12 + count * 4])
        overlay = None
        if flags & 1:
            overlay = array("i")
            overlay.frombytes(payload[12 + count * 4:needed])
        if sys.byteorder != "little":
            samples.byteswap()
            if overlay is not None:
                overlay.byteswap()
        markers: list[Marker] = []
        offset = needed
        for _ in range(marker_count):
            if offset + 5 > len(payload):
                raise ValueError("Truncated graph marker")
            position, size = struct.unpack_from("<IB", payload, offset)
            offset += 5
            if size > 30 or offset + size > len(payload):
                raise ValueError("Invalid graph marker label")
            label = payload[offset:offset + size].decode("utf-8", "replace")
            offset += size
            markers.append(Marker(position, label))
        if offset != len(payload):
            raise ValueError("Extra graph frame bytes")
        return GraphicsEvent("graph", graph=GraphData(samples, overlay, tuple(markers)))
    if kind in (TYPE_PICTURE, TYPE_BASE64_PICTURE):
        if len(payload) < 2:
            raise ValueError("Short picture frame")
        title_len = struct.unpack_from("<H", payload)[0]
        if title_len > 256 or 2 + title_len > len(payload):
            raise ValueError("Invalid picture title")
        title = payload[2:2 + title_len].decode("utf-8", "replace")
        data = payload[2 + title_len:]
        if kind == TYPE_BASE64_PICTURE:
            import base64
            data = base64.b64decode(b"".join(data.split()), validate=True)
        return GraphicsEvent("picture", picture=PictureData(title, data))
    if payload:
        raise ValueError("Control frame must have no payload")
    controls = {TYPE_CLEAR_PICTURES: "clear_pictures", TYPE_HIDE_PICTURES: "hide_pictures", TYPE_HIDE_GRAPH: "hide_graph"}
    if kind not in controls:
        raise ValueError("Unknown graphics frame")
    return GraphicsEvent(controls[kind])


class GraphicsServer:
    """Receive graphics events from one or more local upstream client sessions."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._socket: socket.socket | None = None
        self._thread: Thread | None = None
        # A command can repaint rapidly; retain recent frames instead of
        # letting traces accumulate without a bound while the UI is paused.
        self._events: Queue[GraphicsEvent] = Queue(maxsize=16)
        self._stopped = False

    def start(self) -> "GraphicsServer":
        if os.name != "posix":
            raise OSError("Graphics socket requires Linux")
        if self._socket is not None:
            raise RuntimeError("Graphics server already started")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.parent.chmod(0o700)
        if self.path.exists() or self.path.is_symlink():
            info = self.path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise RuntimeError("Refusing to replace a non-owned graphics socket")
            self.path.unlink()
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.bind(str(self.path))
            self.path.chmod(0o600)
            self._socket.listen(4)
            self._socket.settimeout(0.5)
        except BaseException:
            self._socket.close()
            self._socket = None
            raise
        self._thread = Thread(target=self._serve, name="pm0-graphics", daemon=True)
        self._thread.start()
        return self

    def poll(self) -> list[GraphicsEvent]:
        result: list[GraphicsEvent] = []
        while True:
            try:
                result.append(self._events.get_nowait())
            except Empty:
                return result

    def close(self) -> None:
        self._stopped = True
        if self._socket is not None:
            self._socket.close()
            self._socket = None
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self.path.is_socket():
            self.path.unlink()

    def _serve(self) -> None:
        assert self._socket is not None
        while not self._stopped:
            try:
                conn, _ = self._socket.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(5)
                try:
                    header = _read_exact(conn, HEADER.size)
                    magic, version, kind, length = HEADER.unpack(header)
                    if magic != MAGIC or version != VERSION or length > MAX_FRAME:
                        continue
                    event = decode_frame(kind, _read_exact(conn, length))
                    try:
                        self._events.put_nowait(event)
                    except Full:
                        try:
                            self._events.get_nowait()
                        except Empty:
                            pass
                        try:
                            self._events.put_nowait(event)
                        except Full:
                            pass
                except (OSError, ValueError):
                    continue


def _read_exact(conn: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        block = conn.recv(min(65536, size - len(chunks)))
        if not block:
            raise ValueError("Incomplete graphics frame")
        chunks.extend(block)
    return bytes(chunks)
