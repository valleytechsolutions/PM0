"""Read-only layout view of exact-size raw MIFARE Classic 1K/4K dumps.

Length determines only the candidate memory layout. It does not authenticate a
card, prove that every block was read, or decode any application or brand.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import stat


BLOCK_BYTES = 16
CLASSIC_1K_BYTES = 1024
CLASSIC_4K_BYTES = 4096
SUPPORTED_LENGTHS = frozenset({CLASSIC_1K_BYTES, CLASSIC_4K_BYTES})


@dataclass(frozen=True)
class ClassicBlock:
    number: int
    sector: int
    index_in_sector: int
    offset: int
    data: bytes
    is_trailer: bool

    @property
    def hex_bytes(self) -> str:
        return self.data.hex(" ").upper()

    @property
    def ascii_preview(self) -> str | None:
        """Literal printable bytes only; no text interpretation or key preview."""
        if self.is_trailer:
            return None
        return "".join(chr(value) if 0x20 <= value <= 0x7E else "."
                       for value in self.data)


@dataclass(frozen=True)
class ClassicSector:
    number: int
    blocks: tuple[ClassicBlock, ...]

    @property
    def first_block(self) -> int:
        return self.blocks[0].number

    @property
    def trailer(self) -> ClassicBlock:
        return self.blocks[-1]


@dataclass(frozen=True)
class ClassicDump:
    candidate_layout: str
    byte_length: int
    sectors: tuple[ClassicSector, ...]

    @property
    def block_count(self) -> int:
        return sum(len(sector.blocks) for sector in self.sectors)


def inspect_classic_dump(data: bytes) -> ClassicDump:
    """Interpret raw bytes as a candidate Classic layout without changing them."""
    if not isinstance(data, bytes):
        raise TypeError("Classic dump input must be bytes")
    if len(data) not in SUPPORTED_LENGTHS:
        raise ValueError("Expected an exact 1024-byte 1K or 4096-byte 4K raw dump")

    sizes = (4,) * 16 if len(data) == CLASSIC_1K_BYTES else (4,) * 32 + (16,) * 8
    sectors: list[ClassicSector] = []
    number = 0
    for sector_number, block_count in enumerate(sizes):
        blocks: list[ClassicBlock] = []
        for index in range(block_count):
            offset = number * BLOCK_BYTES
            blocks.append(ClassicBlock(number, sector_number, index, offset,
                                       data[offset:offset + BLOCK_BYTES],
                                       index == block_count - 1))
            number += 1
        sectors.append(ClassicSector(sector_number, tuple(blocks)))
    return ClassicDump("1K" if len(data) == CLASSIC_1K_BYTES else "4K",
                       len(data), tuple(sectors))


def _safe_path(path: Path) -> Path:
    path = Path(path)
    if ".." in path.parts:
        raise ValueError("Classic dump path cannot use parent traversal")
    path = path.absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("Classic dump path cannot contain a symbolic link")
    return path


def inspect_classic_file(path: Path, *, allowed_directories: tuple[Path, ...]) -> ClassicDump:
    """Read one direct .bin save from an allowed folder, bounded to 4 KiB."""
    source = _safe_path(path)
    allowed = {_safe_path(directory) for directory in allowed_directories}
    if source.parent not in allowed or source.suffix.lower() != ".bin":
        raise ValueError("Choose a raw .bin file from a known save folder")

    descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size not in SUPPORTED_LENGTHS:
            raise ValueError("File is not an exact-size raw Classic 1K/4K candidate")
        data = stream.read(CLASSIC_4K_BYTES + 1)
        after = os.fstat(stream.fileno())
        if (len(data) != before.st_size or after.st_size != before.st_size
                or after.st_mtime_ns != before.st_mtime_ns):
            raise OSError("Classic dump changed while reading")
    return inspect_classic_dump(data)
