"""Conservative LF and ISO14443-A observations from the selected RRG client.

Only explicit decoder output becomes a tag record. The original evidence lines
remain attached to each record. A separate read compares identifiers; it does
not prove the rest of a card's contents or that a write succeeded.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from typing import Literal
from uuid import uuid4


Readback = Literal["matched", "mismatched", "unverified"]

_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_EM_ID = re.compile(r"\bEM\s*410x\s+ID\s*[:=]?\s*([0-9a-fA-F]{10})\b", re.I)
_INDALA_RAW = re.compile(r"\bIndala\s*\(len\s*(64|224)\)\s*Raw\s*:\s*([0-9a-fA-F]{9,56})\b", re.I)
_HID_RAW = re.compile(r"\braw\s*:\s*([0-9a-fA-F]{10,24})\b", re.I)
_HID_VALID = re.compile(r"\bValid\s+HID\s+Prox\s+ID\s+found\s*!", re.I)
_HF_UID_LABEL = re.compile(r"^\s*\[\+\]\s*UID\s*:\s*(.*)$", re.I)
_READ_COMMANDS = (
    "lf search", "lf em 410x reader", "lf hid reader", "lf hid watch",
    "lf indala reader", "hf 14a reader", "hf 14a info",
)
_MAX_RECORDS = 500
_MAX_FILE_BYTES = 16 * 1024 * 1024
_MAX_EVIDENCE_CHARS = 16_384


@dataclass(frozen=True)
class TagRecord:
    protocol: str  # EM410X | HID | INDALA | ISO14443A
    identifier: str
    raw: str
    count: int
    source_command: str
    first_seen: str
    last_seen: str
    raw_output: str


def _read_command(command: str) -> str | None:
    command = command.strip()
    if any(option in command.split() for option in ("-h", "--help")):
        return None
    return next((name for name in _READ_COMMANDS
                 if command == name or command.startswith(name + " ")), None)


def _valid_hex(value: str, *, length: int | None = None) -> bool:
    return bool(re.fullmatch(r"[0-9A-F]+", value) and
                (len(value) == length if length is not None else len(value) % 2 == 0))


def _hf_uid(line: str) -> str | None:
    """Read only the UID field printed by the upstream 14a reader/info paths."""
    match = _HF_UID_LABEL.match(line)
    if match is None:
        return None
    tokens = match.group(1).split()
    if not tokens:
        return None
    if re.fullmatch(r"[0-9a-fA-F]+", tokens[0]) and len(tokens[0]) in {8, 14, 20}:
        # A following byte token would make this a longer, unsupported UID.
        if len(tokens) > 1 and re.fullmatch(r"[0-9a-fA-F]{2}", tokens[1]):
            return None
        return tokens[0].upper()
    octets: list[str] = []
    for token in tokens:
        if not re.fullmatch(r"[0-9a-fA-F]{2}", token):
            break
        octets.append(token)
    if len(octets) not in {4, 7, 10}:
        return None
    return "".join(octets).upper()


class _LineParser:
    def __init__(self, command: str):
        self.command = _read_command(command)
        self.fragment = ""
        self.line_number = 0
        self.pending_hid: tuple[str, str, int] | None = None

    def feed(self, chunk: str, *, flush: bool = False) -> list[tuple[str, str, str, str]]:
        if self.command is None or not chunk and not flush:
            return []
        parts = re.split(r"\r\n|\n|\r", self.fragment + chunk)
        self.fragment = "" if flush else parts.pop()
        if flush and parts and parts[-1] == "":
            parts.pop()
        found: list[tuple[str, str, str, str]] = []
        for original in parts:
            self.line_number += 1
            line = _ANSI.sub("", original)
            if "pm3 -->" in line.lower():
                self.pending_hid = None
                continue
            if len(original) > _MAX_EVIDENCE_CHARS:
                continue
            if self.command in {"hf 14a reader", "hf 14a info"}:
                value = _hf_uid(line)
                if value is not None:
                    found.append(("ISO14443A", value, value, original))
                continue
            em = _EM_ID.search(line)
            if em and self.command in {"lf search", "lf em 410x reader"}:
                value = em.group(1).upper()
                found.append(("EM410X", value, value, original))
            indala = _INDALA_RAW.search(line)
            if indala and self.command in {"lf search", "lf indala reader"}:
                width = int(indala.group(1)) // 4
                printed = indala.group(2)
                # RRG prints the first 32-bit word with %x, then fixed-width
                # words. Restore only the omitted leading zeroes.
                if width - 7 <= len(printed) <= width:
                    value = printed.zfill(width).upper()
                    found.append(("INDALA", value, value, original))
            hid = _HID_RAW.search(line)
            if hid and self.command in {"lf search", "lf hid reader", "lf hid watch"}:
                value = hid.group(1).upper()
                if self.command == "lf search":
                    self.pending_hid = (value, original, self.line_number)
                else:
                    found.append(("HID", value, value, original))
            if self.command == "lf search" and _HID_VALID.search(line):
                candidate = self.pending_hid
                if (candidate and self.line_number - candidate[2] <= 8
                        and len(candidate[1]) + len(original) + 1 <= _MAX_EVIDENCE_CHARS):
                    value, raw_line, _ = candidate
                    found.append(("HID", value, value, raw_line + "\n" + original))
                self.pending_hid = None
        return found


def _validate_path(path: Path, workspace_root: Path | None) -> Path:
    path = Path(path)
    if ".." in path.parts:
        raise ValueError("Tag notebook path cannot use parent traversal")
    path = path.absolute()
    if workspace_root is not None:
        root = Path(workspace_root)
        if ".." in root.parts:
            raise ValueError("Tag notebook root cannot use parent traversal")
        root = root.absolute()
        if path != root and root not in path.parents:
            raise ValueError("Tag notebook path is outside the PM0 workspace")
    for candidate in (path, *path.parents):
        if candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)():
            raise ValueError("Tag notebook path cannot contain a symbolic link")
    return path


def _record_from_json(value: object) -> TagRecord:
    if not isinstance(value, dict):
        raise ValueError("Invalid tag notebook record")
    try:
        record = TagRecord(**value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid tag notebook record") from exc
    if (record.protocol not in {"EM410X", "HID", "INDALA", "ISO14443A"}
            or not isinstance(record.identifier, str)
            or not isinstance(record.raw, str)
            or record.identifier != record.raw
            or not re.fullmatch(r"[0-9A-F]{8,56}", record.identifier)
            or (record.protocol == "EM410X" and len(record.identifier) != 10)
            or (record.protocol == "INDALA" and len(record.identifier) not in {16, 56})
            or (record.protocol == "ISO14443A" and len(record.identifier) not in {8, 14, 20})
            or type(record.count) is not int or not 1 <= record.count <= 1_000_000_000
            or not isinstance(record.source_command, str)
            or _read_command(record.source_command) is None
            or (record.protocol == "ISO14443A") !=
               (record.source_command in {"hf 14a reader", "hf 14a info"})
            or not isinstance(record.first_seen, str)
            or not isinstance(record.last_seen, str)
            or not isinstance(record.raw_output, str)
            or len(record.raw_output) > _MAX_EVIDENCE_CHARS):
        raise ValueError("Invalid tag notebook record")
    return record


class TagNotebook:
    """Observe explicit LF/HF lines; a None path disables disk storage."""

    def __init__(self, path: Path | None, *, workspace_root: Path | None = None):
        self.path = _validate_path(path, workspace_root) if path is not None else None
        self.workspace_root = (Path(workspace_root).absolute()
                               if path is not None and workspace_root is not None else None)
        self._records: list[TagRecord] = []
        self._parser: _LineParser | None = None
        self.overflowed = False

    @property
    def records(self) -> tuple[TagRecord, ...]:
        return tuple(self._records)

    def begin_command(self, command: str) -> None:
        """Discard parser context from a previous invocation of this command."""
        if not isinstance(command, str):
            raise TypeError("Command must be text")
        self.flush()
        base = _read_command(command)
        self._parser = _LineParser(base) if base is not None else None

    def observe(self, command: str, output: str) -> bool:
        """Feed a terminal chunk. True means a stored count or record changed."""
        if not isinstance(command, str) or not isinstance(output, str):
            raise TypeError("Command and output must be text")
        base = _read_command(command)
        if base is None:
            self._parser = None
            return False
        if self._parser is None or self._parser.command != base:
            self._parser = _LineParser(base)
        changed = False
        for protocol, identifier, raw, evidence in self._parser.feed(output):
            key = (protocol, identifier)
            timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            for index, record in enumerate(self._records):
                if (record.protocol, record.identifier) == key:
                    self._records[index] = replace(record, count=record.count + 1,
                                                   last_seen=timestamp,
                                                   raw_output=evidence)
                    changed = True
                    break
            else:
                if len(self._records) >= _MAX_RECORDS:
                    self.overflowed = True
                    continue
                self._records.append(TagRecord(protocol, identifier, raw, 1, base,
                                               timestamp, timestamp, evidence))
                changed = True
        return changed

    def flush(self) -> bool:
        """Parse an unfinished final line after an upstream command completes."""
        if self._parser is None or not self._parser.fragment:
            return False
        command = self._parser.command
        fragment = self._parser.fragment
        self._parser.fragment = ""
        return self.observe(command, fragment + "\n") if command is not None else False

    def save(self) -> Path:
        if self.path is None:
            raise OSError("Tag notebook storage is unavailable")
        path = _validate_path(self.path, self.workspace_root)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.parent.chmod(0o700)
        _validate_path(path, self.workspace_root)
        payload = {"format": 1, "records": [asdict(record) for record in self._records]}
        temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(temporary, flags, 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
            path.chmod(0o600)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return path

    def load(self) -> int:
        if self.path is None:
            return 0
        path = _validate_path(self.path, self.workspace_root)
        if not path.exists():
            return 0
        if path.stat().st_size > _MAX_FILE_BYTES:
            raise ValueError("Tag notebook file is too large")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags)
        with os.fdopen(descriptor, "r", encoding="utf-8") as stream:
            try:
                data = json.load(stream)
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise ValueError("Tag notebook file is not valid JSON") from exc
        if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("records"), list):
            raise ValueError("Unsupported tag notebook format")
        values = data["records"]
        if len(values) > _MAX_RECORDS:
            raise ValueError("Tag notebook contains too many records")
        records = [_record_from_json(item) for item in values]
        if len({(item.protocol, item.identifier) for item in records}) != len(records):
            raise ValueError("Tag notebook contains duplicate records")
        self._records = records
        return len(records)


def clone_command(record: TagRecord) -> str | None:
    """Build an upstream write command only when the recorded raw ID suffices."""
    if record.protocol == "EM410X" and _valid_hex(record.identifier, length=10):
        return "lf em 410x clone --id " + record.identifier
    if record.protocol == "HID" and _valid_hex(record.raw):
        return "lf hid clone -r " + record.raw
    if record.protocol == "INDALA" and _valid_hex(record.raw):
        return "lf indala clone -r " + record.raw
    return None


def simulation_command(record: TagRecord) -> str | None:
    """Build a single-tag simulation command; execution still needs confirmation."""
    if record.protocol == "EM410X" and _valid_hex(record.identifier, length=10):
        return "lf em 410x sim --id " + record.identifier
    if record.protocol == "HID" and _valid_hex(record.raw):
        return "lf hid sim -r " + record.raw
    if record.protocol == "INDALA" and _valid_hex(record.raw):
        return "lf indala sim --raw " + record.raw
    return None


def readback_command(record: TagRecord) -> str:
    """Use a reader for the recorded radio protocol."""
    return "hf 14a reader" if record.protocol == "ISO14443A" else "lf search"


def compare_readback(record: TagRecord, output: str, *, read_command: str = "lf search") -> Readback:
    """Compare one explicit same-protocol ID. Silence or ambiguity is unverified."""
    if not isinstance(output, str):
        raise TypeError("Readback output must be text")
    parser = _LineParser(read_command)
    found = parser.feed(output, flush=True)
    candidates = {identifier for protocol, identifier, _, _ in found if protocol == record.protocol}
    if len(candidates) != 1:
        return "unverified"
    return "matched" if record.identifier in candidates else "mismatched"
