"""Pure helpers for ISO 14443-4 APDUs through the RRG Proxmark client.

The selected RRG client accepts ``hf 14a apdu`` with ``--select`` to activate
and select a card and ``--keep`` to leave the RF field on.  PM0 builds commands
here; a caller is responsible for execution, cancellation and cleanup.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
import re
from typing import Iterable


# The pinned RRG client's ``hf 14a apdu -d`` parser reserves three bytes in
# its 512-byte command buffer for the ISO-DEP PCB and CRC.  This is a CLI
# input bound, not a claim about every Proxmark model's ISO-DEP frame size.
MAX_APDU_BYTES = 509
MAX_APDU_COMMANDS = 155
FIELD_OFF_COMMAND = "hf 14a reader --drop"

_HEX_INPUT = re.compile(r"[0-9A-Fa-f ]+\Z")
_HEX_OUTPUT = re.compile(r"[0-9A-Fa-f \t]+\Z")
_ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_RESPONSE_MARKER = re.compile(r"(?:^|[ \t])<<<[ \t]+(.*)\Z")
_STATUS_LINE = re.compile(r"status:[ \t]*([0-9A-Fa-f]{2})[ \t]+([0-9A-Fa-f]{2})(?:[ \t]+-[ \t]*(.*))?\Z", re.I)


@dataclass(frozen=True)
class ApduResponse:
    """An explicit upstream response; the final two bytes are the status word."""

    response_hex: str
    payload_hex: str
    status_word: str
    status_description: str | None = None


def normalize_apdu_hex(value: str) -> str:
    """Validate a command APDU and return uppercase hex without spaces."""

    if not isinstance(value, str) or not _HEX_INPUT.fullmatch(value):
        raise ValueError("APDU must contain only hexadecimal bytes and spaces")
    compact = value.replace(" ", "")
    if len(compact) % 2:
        raise ValueError("APDU hex must have an even number of digits")
    if not 4 <= len(compact) // 2 <= MAX_APDU_BYTES:
        raise ValueError(f"APDU must contain 4 to {MAX_APDU_BYTES} bytes")
    return compact.upper()


def build_apdu_commands(apdus: Iterable[str]) -> tuple[str, ...]:
    """Build one bounded RF session, selecting first and dropping after last.

    The first APDU selects the card, intermediate APDUs keep the RF field on,
    and the last APDU leaves it off.  The caller must issue
    ``FIELD_OFF_COMMAND`` if it cancels after a ``--keep`` command.
    """

    if isinstance(apdus, str):
        raise ValueError("APDUs must be an iterable of hex strings")
    values = tuple(islice(apdus, MAX_APDU_COMMANDS + 1))
    if not values or len(values) > MAX_APDU_COMMANDS:
        raise ValueError(f"APDU sequence must contain 1 to {MAX_APDU_COMMANDS} commands")
    normalized = tuple(normalize_apdu_hex(value) for value in values)
    commands = []
    for index, value in enumerate(normalized):
        options = []
        if index == 0:
            options.append("--select")
        if index < len(normalized) - 1:
            options.append("--keep")
        commands.append(" ".join(("hf 14a apdu", *options, "-d", value)))
    return tuple(commands)


def parse_apdu_response(output: str) -> ApduResponse | None:
    """Parse an RRG ``<<< HEX | ASCII`` response, never echoed ``>>>`` text.

    A separate ``<<< status:`` line is accepted only when its bytes match the
    response trailer.  This deliberately ignores any unmarked hex in logs.
    """

    if not isinstance(output, str):
        return None
    cleaned = _ANSI_ESCAPE.sub("", output)
    response_hex: str | None = None
    status_description: str | None = None
    status_mismatch = False
    for line in re.split(r"[\r\n]+", cleaned):
        marker = _RESPONSE_MARKER.search(line.strip())
        if not marker:
            continue
        body = marker.group(1).strip()
        status = _STATUS_LINE.fullmatch(body)
        if status:
            if response_hex is not None:
                explicit_word = (status.group(1) + status.group(2)).upper()
                if explicit_word != response_hex[-4:]:
                    status_mismatch = True
                else:
                    status_description = (status.group(3) or "").strip() or None
            continue
        raw_hex = body.split("|", 1)[0].strip()
        if not _HEX_OUTPUT.fullmatch(raw_hex):
            continue
        compact = re.sub(r"[ \t]", "", raw_hex).upper()
        if len(compact) < 4 or len(compact) % 2:
            continue
        response_hex = compact
        status_description = None
        status_mismatch = False
    if response_hex is None or status_mismatch:
        return None
    return ApduResponse(response_hex, response_hex[:-4], response_hex[-4:], status_description)
