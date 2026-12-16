"""Read-only view of raw iCLASS/PicoPass dump blocks.

The pinned RRG ``hf iclass dump`` saves consecutive eight-byte blocks, up to
2,048 bytes. Block layout and length alone cannot verify a card read, identify
its security mode, decrypt data, or establish a credential format. Use the RRG
client's ``hf iclass view -f`` and ``hf iclass decrypt -f`` for interpretation.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat


BLOCK_BYTES = 8
MIN_DUMP_BYTES = 3 * BLOCK_BYTES  # A non-secure header has three blocks.
MAX_DUMP_BYTES = 0x100 * BLOCK_BYTES  # cmdhficlass.c tag_data buffer.


@dataclass(frozen=True)
class IclassBlock:
    number: int
    offset: int
    data: bytes

    @property
    def hex_bytes(self) -> str:
        return self.data.hex(" ").upper()


@dataclass(frozen=True)
class IclassDump:
    byte_length: int
    blocks: tuple[IclassBlock, ...]

    @property
    def block_count(self) -> int:
        return len(self.blocks)


def inspect_iclass_dump(data: bytes) -> IclassDump:
    """Split bytes into labelled blocks without decoding or changing them."""
    if not isinstance(data, bytes):
        raise TypeError("iCLASS dump input must be bytes")
    if not MIN_DUMP_BYTES <= len(data) <= MAX_DUMP_BYTES or len(data) % BLOCK_BYTES:
        raise ValueError("Expected 24–2048 raw iCLASS bytes in eight-byte blocks")
    blocks = tuple(
        IclassBlock(number, offset, data[offset:offset + BLOCK_BYTES])
        for number, offset in enumerate(range(0, len(data), BLOCK_BYTES))
    )
    return IclassDump(len(data), blocks)


def _safe_path(path: Path) -> Path:
    path = Path(path)
    if ".." in path.parts:
        raise ValueError("iCLASS dump path cannot use parent traversal")
    path = path.absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("iCLASS dump path cannot contain a symbolic link")
    return path


def inspect_iclass_file(path: Path, *, allowed_directories: tuple[Path, ...]) -> IclassDump:
    """Read one direct .bin file from a known save folder, bounded to 2 KiB."""
    source = _safe_path(path)
    allowed = {_safe_path(directory) for directory in allowed_directories}
    if source.parent not in allowed or source.suffix.lower() != ".bin":
        raise ValueError("Choose a raw .bin file from a known save folder")

    descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or not (
            MIN_DUMP_BYTES <= before.st_size <= MAX_DUMP_BYTES
            and before.st_size % BLOCK_BYTES == 0
        ):
            raise ValueError("File is not an eight-byte-block iCLASS dump candidate")
        data = stream.read(MAX_DUMP_BYTES + 1)
        after = os.fstat(stream.fileno())
        if (len(data) != before.st_size or after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns):
            raise OSError("iCLASS dump changed while reading")
    return inspect_iclass_dump(data)
