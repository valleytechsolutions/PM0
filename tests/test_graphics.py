from array import array
import os
from pathlib import Path
import socket
import struct
import tempfile
import unittest

from pm0.graphics import GraphData, GraphicsServer, Marker, decode_frame, TYPE_GRAPH, TYPE_PICTURE
from pm0.graphics import HEADER, MAGIC, VERSION
from patches.apply_graphics import apply


class GraphicsTests(unittest.TestCase):
    def test_decodes_graph_and_renders_at_cardputer_size(self):
        payload = struct.pack("<III", 4, 1, 1)
        payload += struct.pack("<4i", -10, 5, 10, -2)
        payload += struct.pack("<4i", 0, 2, 4, 6)
        payload += struct.pack("<IB", 2, 3) + b"Tag"
        event = decode_frame(TYPE_GRAPH, payload)
        self.assertEqual(event.kind, "graph")
        self.assertEqual(list(event.graph.samples), [-10, 5, 10, -2])
        self.assertEqual(event.graph.markers, (Marker(2, "Tag"),))
        self.assertEqual(event.graph.render(320, 170).size, (320, 170))

    def test_rejects_truncated_graph(self):
        with self.assertRaises(ValueError):
            decode_frame(TYPE_GRAPH, struct.pack("<III", 3, 0, 0) + b"\0" * 4)

    def test_picture_frame(self):
        event = decode_frame(TYPE_PICTURE, struct.pack("<H", 4) + b"face" + b"image")
        self.assertEqual(event.picture.title, "face")
        self.assertEqual(event.picture.data, b"image")

    def test_graphics_bridge_refuses_unknown_upstream_api(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "client/src"
            source.mkdir(parents=True)
            (source / "proxgui.h").write_text("old api", encoding="utf-8")
            (source / "graph.h").write_text("old graph", encoding="utf-8")
            (source / "guidummy.cpp").write_text("GUI dummy file", encoding="utf-8")
            (root / "client/Makefile").write_text("guidummy.cpp", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "graphics API changed"):
                apply(root)

    @unittest.skipUnless(os.name == "posix", "Unix socket requires Linux")
    def test_server_receives_picture(self):
        with tempfile.TemporaryDirectory() as temp:
            server = GraphicsServer(Path(temp) / "pm0" / "graphics.sock").start()
            try:
                payload = struct.pack("<H", 4) + b"face" + b"image"
                with socket.socket(socket.AF_UNIX) as conn:
                    conn.connect(str(server.path))
                    conn.sendall(HEADER.pack(MAGIC, VERSION, TYPE_PICTURE, len(payload)) + payload)
                import time
                for _ in range(50):
                    events = server.poll()
                    if events:
                        break
                    time.sleep(0.01)
                self.assertEqual(events[0].picture.title, "face")
            finally:
                server.close()


if __name__ == "__main__":
    unittest.main()
