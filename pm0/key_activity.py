"""Small, opt-in activity model for selected upstream key commands.

This observes the same PTY output as the raw console. It never sends commands,
changes upstream output, or writes keys to disk. Patterns follow the pinned RRG
client at 7c53d465498beaead1ce0bf901bb8d2ae577e29e; unfamiliar output is
left to the normal console rather than interpreted as a result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re


@dataclass(frozen=True)
class KeyProgress:
    """A measured position within one upstream phase, never overall progress."""

    label: str
    done: int
    total: int

    @property
    def fraction(self) -> float:
        return self.done / self.total


@dataclass(frozen=True)
class ReportedKey:
    """A key explicitly reported by upstream; `source` retains its meaning."""

    sector: int | None
    key_type: str | None
    value: str = field(repr=False)
    source: str = "reported"


@dataclass(frozen=True)
class KeyActivitySnapshot:
    command: str
    kind: str
    phase: str
    strategy: int | None
    progress: KeyProgress | None
    keys: tuple[ReportedKey, ...]


_COMMAND = re.compile(r"^hf\s+(?:mf\s+(autopwn|fchk|chk)|mfp\s+(chk)|iclass\s+(chk))(?=\s|$)", re.I)
_MFC_FOUND = re.compile(
    r"^\[\+\]\s+Target sector\s+(\d{1,3})\s+key type\s+([AB])\s+--\s+"
    r"found valid key\s+\[\s*([0-9a-f]{12})\s*\]"
    r"(?:\s+\(used for nested / hardnested attack\))?$", re.I,
)
_MFC_FOUND_UNASSIGNED = re.compile(r"^\[\+\]\s+Found valid key\s+\[\s*([0-9a-f]{12})\s*\]$", re.I)
_MFC_ROW = re.compile(
    r"^\[\+\]\s+(\d{3})\s*\|\s*\d{3}\s*\|\s*([0-9a-f]{12}|-{12})\s*\|\s*"
    r"([01DSURNHCAP])\s*\|\s*([0-9a-f]{12}|-{12})\s*\|\s*([01DSURNHCAP])"
    r"(?:\s+\(\s*\*\s*\))?\s*$", re.I,
)
_MFP_FOUND = re.compile(
    r"^\[=\]\s+Found key for sector\s+(\d{1,3})\s+key\s+([AB])\s+"
    r"\[\s*([0-9a-f]{32})\s*\]$", re.I,
)
_MFP_ROW = re.compile(
    r"^\[=\]\s+(\d{3})\s*\|\s*([0-9a-f]{32}|-{32})\s*\|\s*"
    r"([0-9a-f]{32}|-{32})\s*$", re.I,
)
_ICLASS_FOUND = re.compile(r"^\[\+\]\s+Found valid key\s+((?:[0-9a-f]{2}\s*){8})$", re.I)
_STRATEGY = re.compile(r"^\[=\]\s+Running strategy\s+([12])$", re.I)
_PHASE = re.compile(
    r"^\[=\]\s+---\s+Enter\s+"
    r"(dictionary|darkside|read B key|nested|hardnested|static nested)(?:\s+key)?\s+recovery mode\s+-+$",
    re.I,
)
_FCHK_PROGRESS = re.compile(
    r"^\[[\\|/\-]\]\s+Testing\s+(\d+)/\s*(\d+)\s+\(\s*\d+(?:\.\d+)?\s*%\s*\)\s*$",
    re.I,
)
_ICLASS_PROGRESS = re.compile(r"^\[[\\|/\-]\]\s+Chunk\s+\[(\d+)/(\d+)\]\s*$", re.I)

_MFC_SOURCE = {
    "1": "success", "D": "dictionary", "S": "darkside", "U": "user",
    "R": "reused", "N": "nested", "H": "hardnested", "C": "staticnested",
    "A": "key A",
}
_PHASE_LABEL = {
    "dictionary": "Dictionary recovery", "darkside": "Darkside recovery",
    "read b key": "Reading key B", "nested": "Nested recovery",
    "hardnested": "Hardnested recovery", "static nested": "Static nested recovery",
}


def _kind(command: str) -> str | None:
    """Only a single, directly named command can claim interpreted output."""
    if ";" in command or "\n" in command or "\r" in command:
        return None
    matched = _COMMAND.match(command.strip())
    if not matched:
        return None
    # Help contains examples and must never populate a live key view.
    if any(part in {"-h", "--help"} for part in command.split()):
        return None
    if matched.group(1):
        return "classic_" + matched.group(1).lower()
    if matched.group(2):
        return "mfp_chk"
    return "iclass_chk"


class KeyActivity:
    """Incremental, bounded parser for key activity in one selected command.

    Call ``reset(command)`` immediately before sending a command to the client,
    then ``feed(event.text)`` for every raw PTY output event. ``snapshot()`` is
    ``None`` for commands without a supported view. Output from other commands
    should never be fed into an old activity after another command starts.
    """

    _MAX_LINE = 4096
    _MAX_KEYS = 256  # More than Classic or Plus can report, but bounds hostile output.

    def __init__(self, command: str = "") -> None:
        self.reset(command)

    def reset(self, command: str = "") -> None:
        self.command = command.strip()
        self.kind = _kind(self.command)
        self.phase = {
            "classic_autopwn": "Checking Classic keys",
            "classic_fchk": "Checking Classic dictionary",
            "classic_chk": "Checking Classic dictionary",
            "mfp_chk": "Checking Plus keys",
            "iclass_chk": "Checking iCLASS keys",
        }.get(self.kind, "")
        self.strategy: int | None = None
        self.progress: KeyProgress | None = None
        self._slots: dict[tuple[int, str], ReportedKey] = {}
        self._unassigned: dict[str, ReportedKey] = {}
        self._line = ""
        self._drop_line = False
        self._ansi_state = "text"

    def snapshot(self) -> KeyActivitySnapshot | None:
        if self.kind is None:
            return None
        keys = (*self._slots.values(), *self._unassigned.values())
        return KeyActivitySnapshot(self.command, self.kind, self.phase,
                                   self.strategy, self.progress, keys)

    def feed(self, text: str) -> bool:
        """Consume raw PTY text. Return whether the interpreted view changed."""
        if self.kind is None:
            return False
        changed = False
        for char in text:
            state = self._ansi_state
            if state == "esc":
                self._ansi_state = "csi" if char == "[" else "osc" if char == "]" else "text"
                continue
            if state == "csi":
                if "@" <= char <= "~":
                    self._ansi_state = "text"
                continue
            if state == "osc":
                if char == "\x07":
                    self._ansi_state = "text"
                elif char == "\x1b":
                    self._ansi_state = "osc_esc"
                continue
            if state == "osc_esc":
                self._ansi_state = "text" if char == "\\" else "osc"
                continue
            if char == "\x1b":
                self._ansi_state = "esc"
            elif char in "\r\n":
                if not self._drop_line:
                    changed = self._accept_line(self._line) or changed
                self._line = ""
                self._drop_line = False
            elif char == "\b":
                self._line = self._line[:-1]
            elif char == "\t" or char >= " ":
                if not self._drop_line:
                    self._line += " " if char == "\t" else char
                    if len(self._line) > self._MAX_LINE:
                        self._line = ""
                        self._drop_line = True
        # INPLACE progress has no newline; accept a complete frame at the end
        # of a PTY event without guessing from an unfinished key line.
        if not self._drop_line:
            changed = self._accept_progress(self._line) or changed
        return changed

    def _accept_line(self, line: str) -> bool:
        line = line.strip()
        if not line:
            return False
        if self._accept_progress(line):
            return True
        if self.kind in {"classic_autopwn", "classic_fchk", "classic_chk"}:
            return self._accept_classic(line)
        if self.kind == "mfp_chk":
            return self._accept_mfp(line)
        return self._accept_iclass(line)

    def _accept_progress(self, line: str) -> bool:
        if self.kind in {"classic_fchk", "classic_chk"}:
            match = _FCHK_PROGRESS.fullmatch(line.strip())
            if match:
                done, total = map(int, match.groups())
                if 0 <= done <= total and total > 0:
                    next_value = KeyProgress(f"Strategy {self.strategy or 1}", done, total)
                    if next_value != self.progress:
                        self.progress = next_value
                        return True
        elif self.kind == "iclass_chk":
            match = _ICLASS_PROGRESS.fullmatch(line.strip())
            if match:
                done, total = map(int, match.groups())
                if 0 <= done <= total and total > 0:
                    next_value = KeyProgress("Dictionary position", done, total)
                    if next_value != self.progress:
                        self.progress = next_value
                        return True
        return False

    def _accept_classic(self, line: str) -> bool:
        match = _STRATEGY.fullmatch(line)
        if match:
            strategy = int(match.group(1))
            if strategy != self.strategy:
                self.strategy = strategy
                self.progress = None
                return True
            return False
        if self.kind == "classic_autopwn":
            match = _PHASE.fullmatch(line)
            if match:
                phase = _PHASE_LABEL[match.group(1).lower()]
                if phase != self.phase:
                    self.phase = phase
                    self.progress = None
                    return True
                return False
        match = _MFC_FOUND.fullmatch(line)
        if match:
            sector, key_type, value = match.groups()
            return self._record(ReportedKey(int(sector), key_type.upper(), value.upper()))
        match = _MFC_FOUND_UNASSIGNED.fullmatch(line)
        if match:
            return self._record(ReportedKey(None, None, match.group(1).upper()))
        match = _MFC_ROW.fullmatch(line)
        if match:
            sector = int(match.group(1))
            changed = False
            for key_type, value, code in (("A", match.group(2), match.group(3)),
                                          ("B", match.group(4), match.group(5))):
                source = _MFC_SOURCE.get(code.upper())
                if source and value != "------------":
                    changed = self._record(ReportedKey(sector, key_type, value.upper(), source)) or changed
            return changed
        return False

    def _accept_mfp(self, line: str) -> bool:
        match = _MFP_FOUND.fullmatch(line)
        if match:
            sector, key_type, value = match.groups()
            return self._record(ReportedKey(int(sector), key_type.upper(), value.upper()))
        match = _MFP_ROW.fullmatch(line)
        if match:
            sector = int(match.group(1))
            changed = False
            for key_type, value in (("A", match.group(2)), ("B", match.group(3))):
                if value != "-" * 32:
                    changed = self._record(ReportedKey(sector, key_type, value.upper())) or changed
            return changed
        return False

    def _accept_iclass(self, line: str) -> bool:
        match = _ICLASS_FOUND.fullmatch(line)
        if match:
            value = "".join(match.group(1).split()).upper()
            return self._record(ReportedKey(None, None, value))
        return False

    def _record(self, key: ReportedKey) -> bool:
        if key.sector is None:
            if key.value in self._unassigned or any(item.value == key.value for item in self._slots.values()):
                return False
            if len(self._slots) + len(self._unassigned) >= self._MAX_KEYS:
                return False
            self._unassigned[key.value] = key
            return True
        identity = (key.sector, key.key_type or "")
        earlier = self._slots.get(identity)
        # A table's source code is more specific than the earlier success line.
        if earlier is not None and earlier.value == key.value:
            if earlier.source == key.source or (earlier.source not in {"reported", "success"}
                                                and key.source in {"reported", "success"}):
                return False
        self._unassigned.pop(key.value, None)
        if earlier is None and len(self._slots) + len(self._unassigned) >= self._MAX_KEYS:
            return False
        self._slots[identity] = key
        return True
