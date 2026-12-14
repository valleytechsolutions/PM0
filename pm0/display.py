"""The CardputerZero screen: a 320x170 RGB565 framebuffer."""

try:
    import fcntl
except ModuleNotFoundError:  # allow host tests of the framebuffer layout
    fcntl = None
import mmap
import os
import struct

FBIOGET_VSCREENINFO = 0x4600
FBIOGET_FSCREENINFO = 0x4602
_HIGH_RED = [v & 0xF8 for v in range(256)]
_HIGH_GREEN = [v >> 5 for v in range(256)]
_LOW_GREEN = [v << 3 & 0xE0 for v in range(256)]
_LOW_BLUE = [v >> 3 for v in range(256)]


def fixed_screeninfo(buffer, pointer_size=None):
    """Read smem_len and line_length from Linux's fb_fix_screeninfo layout."""
    word = struct.calcsize("P") if pointer_size is None else pointer_size
    if word not in (4, 8):
        raise ValueError("Unsupported framebuffer ABI pointer size")
    smem_len_offset = 16 + word
    # Four u32 fields and three u16 fields precede the aligned line_length.
    stride_offset = (smem_len_offset + 4 * 4 + 3 * 2 + 3) & ~3
    if len(buffer) < stride_offset + 4:
        raise ValueError("Framebuffer fixed information is truncated")
    size = struct.unpack_from("=I", buffer, smem_len_offset)[0]
    stride = struct.unpack_from("=I", buffer, stride_offset)[0]
    return size, stride


def to_rgb565(img):
    """The picture as the screen takes it, made with Pillow alone. It never touches numpy, which the alert tones
    load on their own thread: a frame drawn while that import is still running would fail."""
    from PIL import Image, ImageChops
    r, g, b = img.convert("RGB").split()
    high = ImageChops.add(r.point(_HIGH_RED), g.point(_HIGH_GREEN))
    low = ImageChops.add(g.point(_LOW_GREEN), b.point(_LOW_BLUE))
    return Image.merge("LA", (low, high)).tobytes()


class FramebufferDisplay:
    def __init__(self, device=None):
        if fcntl is None:
            raise OSError("Linux framebuffer support is unavailable")
        self.device = (device or os.environ.get("LV_LINUX_FBDEV_DEVICE")
                       or os.environ.get("APPLAUNCH_LINUX_FBDEV_DEVICE") or "/dev/fb0")
        self.fd = os.open(self.device, os.O_RDWR)
        try:
            var = bytearray(160)
            fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, var)
            self.width, self.height, _, _, _, _, self.bpp = struct.unpack_from("7I", var, 0)
            fix = bytearray(128)
            fcntl.ioctl(self.fd, FBIOGET_FSCREENINFO, fix)
            self.size, self.stride = fixed_screeninfo(fix)
            if self.bpp != 16:
                raise OSError("Expected a 16-bit framebuffer")
            if self.size < self.stride * self.height or self.stride < self.width * 2:
                raise OSError("Invalid framebuffer size or line stride")
            self.map = mmap.mmap(self.fd, self.size, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        except Exception:
            os.close(self.fd)
            raise

    def show(self, img):
        if img.size != (self.width, self.height):
            img = img.resize((self.width, self.height))
        data = to_rgb565(img)
        row = self.width * 2
        if self.stride == row:
            self.map.seek(0)
            self.map.write(data)
        else:
            for y in range(self.height):
                self.map.seek(y * self.stride)
                self.map.write(data[y * row:(y + 1) * row])

    def close(self):
        try:
            self.map.seek(0)
            self.map.write(b"\x00" * min(self.size, self.stride * self.height))
            self.map.close()
        finally:
            os.close(self.fd)
