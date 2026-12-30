"""Bounded, opt-in records of one upstream Proxmark field command.

The upstream client remains the authority for RFID results. This module keeps
its raw output and extracts only a few explicitly labelled facts for the small
screen. Recording output never means a write, capture, or read succeeded.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from uuid import uuid4


DEFAULT_MAX_BYTES = 256 * 1024
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_ICLASS_PREFIX = re.compile(
    r"^\s*(?:\[[+!#=]\]\s*)?(?:iCLASS\s*/\s*Picopass\s+)?CSN(?:\.+|[:=])\s*",
    re.I,
)
_EIGHT_BYTES = re.compile(r"((?:[0-9a-f]{2}[ \t:\-]?){7}[0-9a-f]{2})(?![0-9a-f])", re.I)
_TRACE_BYTES = re.compile(
    r"^\s*(?:\[[+!#=]\]\s*)?Recorded\s+activity\s*"
    r"\(\s*(?:TraceLen\s*=\s*)?(\d+)\s+bytes?\s*\)",
    re.I,
)
_LF_SAMPLES = re.compile(
    r"^\s*(?:\[[+!#=]\]\s*)?(?:Got|Received|Done:)\s*(\d+)\s+samples\b",
    re.I,
)
_CLIENT_PROMPT = re.compile(r"(?m)^[ \t]*(?:\[[^\]\n]+\][ \t]*)?pm3[ \t]*-->[ \t]*\Z", re.I)


def _screen_text(raw: str) -> str:
    """Discard terminal controls for display and conservative parsing only."""
    clean = _ANSI.sub("", raw).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(char for char in clean if char == "\n" or char == "\t" or ord(char) >= 32)


def _facts(workflow_key: str | None, command: str, text: str) -> tuple[str, ...]:
    """Extract exact upstream labels, never plausible unlabeled hex strings."""
    if any(option in {"-h", "--help"} for option in command.split()):
        return ()
    facts: list[str] = []
    lines = text.splitlines()
    if workflow_key in {"iclass_reader", "iclass_dump"} or command.startswith("hf iclass "):
        for line in lines:
            prefix = _ICLASS_PREFIX.match(line)
            if prefix is None:
                continue
            found = _EIGHT_BYTES.match(line, prefix.end())
            if found is None:
                continue
            remainder = line[found.end():].strip().lower()
            if remainder and remainder != "uid":
                continue
            value = re.sub(r"[^0-9a-f]", "", found.group(1), flags=re.I).upper()
            if len(value) == 16:
                fact = "CSN " + value
                if fact not in facts:
                    facts.append(fact)
    if workflow_key in {"hf_sniff", "hf_trace"} or command.startswith(("hf 14a sniff", "trace list")):
        for line in lines:
            match = _TRACE_BYTES.match(line)
            if match is not None:
                facts.append("Trace buffer " + match.group(1) + " bytes")
                break
    if workflow_key == "lf_sniff" or command.startswith("lf sniff"):
        for line in lines:
            match = _LF_SAMPLES.match(line)
            if match is not None:
                facts.append("LF capture " + match.group(1) + " samples")
                break
    return tuple(facts)


def _private_session_dir(workspace: Path) -> Path:
    root = Path(workspace).expanduser()
    # Refuse an existing symlink in the path, including one above the workspace.
    if any(part.is_symlink() for part in (root, *root.parents)):
        raise OSError("The PM0 workspace must not contain a symbolic link")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink():
        raise OSError("The PM0 workspace must not be a symbolic link")
    directory = root / "sessions"
    if directory.is_symlink():
        raise OSError("The session directory must not be a symbolic link")
    directory.mkdir(exist_ok=True, mode=0o700)
    if directory.is_symlink() or directory.resolve().parent != root.resolve():
        raise OSError("The session directory escapes the PM0 workspace")
    directory.chmod(0o700)
    return directory


@dataclass(frozen=True)
class FieldSnapshot:
    workflow_key: str | None
    label: str
    command: str
    endpoint: str | None
    status: str  # running | recorded | unknown; never an RFID success state
    summary: str
    lines: tuple[str, ...]
    findings: tuple[str, ...]
    raw_text: str = field(repr=False)
    bytes_seen: int = 0
    truncated: bool = False
    saved_path: Path | None = None


class FieldSession:
    """One selected command's PTY output, with an explicit private save step."""

    def __init__(self, workflow_key: str | None, command: str, endpoint: str | None,
                 *, label: str | None = None, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        if not isinstance(command, str) or not command.strip():
            raise ValueError("A field session needs a command")
        if not isinstance(max_bytes, int) or max_bytes < 1:
            raise ValueError("max_bytes must be positive")
        self.workflow_key = workflow_key
        self.command = command.strip()
        self.endpoint = endpoint
        self.label = label or self.command
        self.max_bytes = max_bytes
        self.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._raw_text = ""
        self._bytes_seen = 0
        self._truncated = False
        self._status = "running"
        self._saved_path: Path | None = None

    def feed(self, chunk: str) -> None:
        if not isinstance(chunk, str):
            raise TypeError("PTY output must be text")
        if not chunk:
            return
        normalized = chunk.encode("utf-8", "replace").decode("utf-8")
        raw_bytes = normalized.encode("utf-8")
        self._bytes_seen += len(raw_bytes)
        combined = (self._raw_text + normalized).encode("utf-8")
        if len(combined) > self.max_bytes:
            combined = combined[-self.max_bytes:]
            self._truncated = True
        self._raw_text = combined.decode("utf-8", "ignore")
        self._status = "running"

    def mark_unknown(self) -> None:
        """The client ended; no inference about the RFID operation is possible."""
        self._status = "unknown"

    @property
    def at_prompt(self) -> bool:
        """True only when the selected client's most recent output ends at its prompt."""
        return bool(_CLIENT_PROMPT.search(_screen_text(self._raw_text)))

    def snapshot(self) -> FieldSnapshot:
        readable = _screen_text(self._raw_text)
        findings = _facts(self.workflow_key, self.command, readable)
        lines = tuple(line[:160] for line in readable.splitlines() if line.strip())[-8:]
        summary = (findings[0] if findings else
                   "Output captured; inspect raw console" if self._bytes_seen else
                   "Waiting for upstream output")
        return FieldSnapshot(
            self.workflow_key, self.label, self.command, self.endpoint,
            self._status, summary, lines, findings, self._raw_text,
            self._bytes_seen, self._truncated, self._saved_path,
        )

    def save(self, workspace: Path) -> Path:
        """Atomically save the bounded raw output and provenance; no result claim."""
        directory = _private_session_dir(Path(workspace))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        name = f"field-{stamp}-{uuid4().hex[:12]}.json"
        destination = directory / name
        temporary = directory / (name + ".tmp")
        snapshot = self.snapshot()
        payload = {
            "format": 1,
            "workflow_key": self.workflow_key,
            "label": self.label,
            "command": self.command,
            "endpoint": self.endpoint,
            "started_at": self.started_at,
            "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": "recorded",
            "outcome": "unverified",
            "bytes_seen": snapshot.bytes_seen,
            "truncated": snapshot.truncated,
            "findings": list(snapshot.findings),
            "raw_text": snapshot.raw_text,
        }
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL |
                             getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            if temporary.is_symlink() or directory.is_symlink() or destination.exists() or destination.is_symlink():
                raise OSError("The session destination changed during save")
            os.replace(temporary, destination)
            destination.chmod(0o600)
        finally:
            temporary.unlink(missing_ok=True)
        self._saved_path = destination
        self._status = "recorded"
        return destination
