"""Framebuffer ABI checks for the Cardputer Zero's 64-bit Linux image."""

import io
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

from pm0 import display


class DisplayTests(unittest.TestCase):
    def test_arm64_framebuffer_uses_line_length_not_xpanstep(self):
        backing = io.BytesIO(bytearray(640 * 170))

        def ioctl(_fd, request, buffer):
            if request == display.FBIOGET_VSCREENINFO:
                struct.pack_into("=7I", buffer, 0, 320, 170, 320, 170, 0, 0, 16)
            else:
                # fb_fix_screeninfo on AArch64: smem_len at 24, xpanstep at
                # 40, and line_length at 48. Panning can be zero on this LCD.
                struct.pack_into("=I", buffer, 24, 640 * 170)
                struct.pack_into("=H", buffer, 40, 0)
                struct.pack_into("=I", buffer, 48, 640)

        with patch.object(display, "fcntl", SimpleNamespace(ioctl=ioctl)), \
                patch.object(display.os, "open", return_value=3), \
                patch.object(display.os, "close"), \
                patch.object(display, "mmap", SimpleNamespace(
                    mmap=lambda *_args: backing, MAP_SHARED=1, PROT_READ=1, PROT_WRITE=2)):
            screen = display.FramebufferDisplay()
            self.assertEqual((screen.width, screen.height, screen.stride), (320, 170, 640))
            screen.show(Image.new("RGB", (320, 170), "red"))
            self.assertEqual(backing.getvalue()[:2], b"\x00\xf8")
            screen.close()

    def test_rejects_truncated_fixed_screeninfo(self):
        with self.assertRaises(ValueError):
            display.fixed_screeninfo(bytearray(47), pointer_size=8)

    def test_launcher_framebuffer_override_precedence(self):
        with patch.dict(display.os.environ, {
            "LV_LINUX_FBDEV_DEVICE": "/dev/fb2",
            "APPLAUNCH_LINUX_FBDEV_DEVICE": "/dev/fb1",
        }), patch.object(display, "fcntl", SimpleNamespace()), \
                patch.object(display.os, "open", side_effect=OSError("probe")) as opened:
            with self.assertRaisesRegex(OSError, "probe"):
                display.FramebufferDisplay()
        opened.assert_called_once_with("/dev/fb2", display.os.O_RDWR)


if __name__ == "__main__":
    unittest.main()
