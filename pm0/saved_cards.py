"""Browse local Proxmark saves and export their original bytes or PM0 observations.

An observed identifier is not a card memory dump.  PM0 therefore exports it as
PM0 JSON, while a selected upstream save is copied byte for byte with a digest.
No Flipper or other card format is inferred from either source.
"""

from __future__ import annotations

from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

from .tag_records import TagRecord


# RRG keeps preferences and logs under ~/.proxmark3, while dump output defaults
# to the user's home directory or file.default.dumppath in preferences.json.
DUMP_SUFFIXES = frozenset({".bin", ".eml", ".mct", ".mfd", ".json"})
MAX_DUMPS = 500
MAX_EXPORT_BYTES = 256 * 1024 * 1024
MAX_PREFS_BYTES = 64 * 1024


def _safe_path(path: Path) -> Path:
    path = Path(path)
    if ".." in path.parts:
        raise ValueError("Saved-card path cannot use parent traversal")
    path = path.absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("Saved-card path cannot contain a symbolic link")
    return path


def _is_dump(path: Path) -> bool:
    if path.suffix.lower() not in DUMP_SUFFIXES or path.name.startswith("."):
        return False
    # This is an application preference, not an RRG card save.
    if path.name.lower() in {"preferences.json", "settings.json", "connections.json"}:
        return False
    try:
        return path.is_file() and not path.is_symlink()
    except OSError:
        return False


def _rrg_dump_directory(home: Path) -> Path:
    """Use the current RRG dump path, falling back to its home default."""
    preferences = home / ".proxmark3" / "preferences.json"
    try:
        preferences = _safe_path(preferences)
        descriptor = os.open(preferences, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            before = os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_PREFS_BYTES:
                return home
            raw = stream.read(MAX_PREFS_BYTES + 1)
        if len(raw) > MAX_PREFS_BYTES:
            return home
        settings = json.loads(raw)
        value = settings.get("file.default.dumppath") if isinstance(settings, dict) else None
        if not isinstance(value, str) or not value or not Path(value).is_absolute():
            return home
        candidate = _safe_path(Path(value))
        return candidate if candidate.is_dir() else home
    except (OSError, ValueError, UnicodeError, TypeError):
        return home


def saved_file_directories(home: Path, workspace: Path) -> tuple[Path, ...]:
    """Return direct, safe folders for upstream dumps and PM0 imports."""
    home = Path(home)
    sources = (_rrg_dump_directory(home), home / ".proxmark3", Path(workspace) / "dumps")
    found: list[Path] = []
    for source in sources:
        try:
            safe = _safe_path(source)
            if safe not in found:
                found.append(safe)
        except (OSError, ValueError):
            continue
    return tuple(found)


def list_saved_files(directories: tuple[Path, ...]) -> list[Path]:
    """List direct files in known save folders, without following nested trees."""
    found: list[tuple[float, Path]] = []
    for directory in directories:
        try:
            root = _safe_path(directory)
            for path in root.iterdir():
                if _is_dump(path):
                    found.append((path.stat().st_mtime, path))
        except (OSError, ValueError):
            continue
    return [path for _, path in sorted(found, key=lambda item: (-item[0], str(item[1])))[:MAX_DUMPS]]


def _export_directory(workspace: Path) -> Path:
    root = _safe_path(workspace)
    target = _safe_path(root / "exports")
    target.mkdir(parents=True, exist_ok=True, mode=0o700)
    _safe_path(target)
    target.chmod(0o700)
    return target


def _new_file(path: Path):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                         getattr(os, "O_NOFOLLOW", 0), 0o600)
    return os.fdopen(descriptor, "wb")


def export_record(record: TagRecord, workspace: Path) -> Path:
    """Write one observed ID and its upstream evidence as private PM0 JSON."""
    if not isinstance(record, TagRecord):
        raise TypeError("Expected a PM0 tag record")
    directory = _export_directory(workspace)
    name = f"pm0-tag-{record.protocol.lower()}-{record.identifier}-{uuid4().hex[:8]}.json"
    target = _safe_path(directory / name)
    payload = {
        "format": "pm0-observed-tag",
        "version": 1,
        "kind": "identifier-observation",
        "note": "This is a reported identifier and evidence, not a card memory dump.",
        "record": asdict(record),
    }
    created = False
    try:
        output = _new_file(target)
        created = True
        with output:
            output.write((json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    except Exception:
        if created:
            target.unlink(missing_ok=True)
        raise
    return target


def export_saved_file(source: Path, directories: tuple[Path, ...], workspace: Path) -> tuple[Path, str]:
    """Copy a selected upstream save unchanged and write its SHA-256 sidecar."""
    source = _safe_path(source)
    allowed = {_safe_path(directory) for directory in directories}
    if source.parent not in allowed or not _is_dump(source):
        raise ValueError("Choose a regular file from a known save folder")
    directory = _export_directory(workspace)
    if directory == source.parent:
        raise ValueError("Source and export folders must differ")
    name = f"{source.stem[:96]}-{uuid4().hex[:8]}{source.suffix}"
    target = _safe_path(directory / name)
    sidecar = _safe_path(directory / (name + ".sha256"))
    digest = hashlib.sha256()
    copied = 0
    created_target = False
    created_sidecar = False
    try:
        descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as original:
            before = os.fstat(original.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_EXPORT_BYTES:
                raise ValueError("Selected file is not a supported regular save")
            output = _new_file(target)
            created_target = True
            with output:
                for chunk in iter(lambda: original.read(1024 * 1024), b""):
                    copied += len(chunk)
                    if copied > MAX_EXPORT_BYTES:
                        raise ValueError("Selected file exceeds the 256 MiB export limit")
                    output.write(chunk)
                    digest.update(chunk)
            after = os.fstat(original.fileno())
            if (copied != before.st_size or after.st_size != before.st_size
                    or after.st_mtime_ns != before.st_mtime_ns):
                raise OSError("Source save changed during export")
        value = digest.hexdigest()
        output = _new_file(sidecar)
        created_sidecar = True
        with output:
            output.write(f"{value}  {name}\n".encode("ascii"))
        return target, value
    except Exception:
        if created_target:
            target.unlink(missing_ok=True)
        if created_sidecar:
            sidecar.unlink(missing_ok=True)
        raise
