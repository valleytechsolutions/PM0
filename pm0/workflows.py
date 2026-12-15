"""Small-screen guides for upstream Proxmark commands.

The workflow menu offers entry points into the exact selected RRG client. It
does not implement a second RFID protocol stack or interpret a command as
successful before the upstream client reports its result.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import shlex


@dataclass(frozen=True)
class Workflow:
    key: str
    label: str
    command: str
    prefill: str
    description: str
    impact: str  # read | capture | write | simulate | test
    input_hint: str

    @property
    def requires_confirmation(self) -> bool:
        return self.impact in {"write", "simulate", "test"}


# Command paths and examples are checked against the RRG client help. The
# running client's command catalog remains the authority when versions change.
WORKFLOWS: tuple[Workflow, ...] = (
    Workflow("lf_search", "Identify LF tag", "lf search", "lf search",
             "Search for a low-frequency tag and show the upstream decoder result.",
             "read", "Place one tag on the LF antenna."),
    Workflow("lf_em_watch", "Watch EM410x tags", "lf em 410x reader", "lf em 410x reader -@",
             "Continuously read EM410x tags until interrupted in the console.",
             "read", "Use Ctrl+C to stop the continuous reader."),
    Workflow("lf_hid_watch", "Watch HID tags", "lf hid watch", "lf hid watch",
             "Continuously read compatible HID tags until interrupted.",
             "read", "Use Ctrl+C to stop the continuous reader."),
    Workflow("hf_sniff", "Capture HF traffic", "hf 14a sniff", "hf 14a sniff",
             "Capture ISO14443-A traffic between a card and reader.",
             "capture", "Use hf 14a list to inspect the resulting trace."),
    Workflow("hf_trace", "Review HF trace", "trace list", "trace list -t 14a -c",
             "Show the captured HF trace using the upstream decoder.",
             "read", "Run an HF capture first; -t 14a decodes ISO14443-A."),
    Workflow("lf_sniff", "Capture LF signal", "lf sniff", "lf sniff",
             "Capture a low-frequency signal into the Proxmark sample buffer.",
             "capture", "Configure LF trigger and samples in the command editor if needed."),
    Workflow("iclass_reader", "Identify iCLASS", "hf iclass reader", "hf iclass reader",
             "Read iCLASS or PicoPass identity and card details.",
             "read", "Place one card on the HF antenna."),
    Workflow("iclass_dump", "Dump iCLASS", "hf iclass dump", "hf iclass dump",
             "Ask the upstream client to read card memory with available credentials.",
             "read", "Add -k or --ki if the card needs a debit key; inspect upstream output for the saved file."),
    Workflow("classic_autopwn", "Classic key recovery", "hf mf autopwn", "hf mf autopwn",
             "Run upstream MIFARE Classic key recovery with PM0's key activity view.",
             "read", "Keep the card on the HF antenna during recovery."),
    Workflow("em_clone", "Write EM410x copy", "lf em 410x clone", "lf em 410x clone --id ",
             "Encode an EM410x ID onto a supported writable tag.",
             "write", "Enter the 10-digit hex ID after --id; place a writable tag on LF."),
    Workflow("hid_clone", "Write HID copy", "lf hid clone", "lf hid clone -r ",
             "Encode a HID value onto a supported writable tag.",
             "write", "Enter raw hex after -r, or use -w with --fc and --cn."),
    Workflow("indala_clone", "Write Indala copy", "lf indala clone", "lf indala clone -r ",
             "Encode an Indala value onto a supported writable tag.",
             "write", "Enter raw hex after -r, or use --fc with --cn."),
    Workflow("hid_brute", "HID brute-force", "lf hid brute",
             "lf hid brute -w H10301 --field cn --fc ",
             "Iterate HID card values against an authorized reader using the upstream command.",
             "test", "Enter a decimal facility code, then review the full command."),
    Workflow("em_sim", "Emulate EM410x", "lf em 410x sim", "lf em 410x sim --id ",
             "Emulate one EM410x value until stopped.",
             "simulate", "Enter the 10-digit hex ID after --id; use Ctrl+C to stop."),
    Workflow("hid_sim", "Emulate HID", "lf hid sim", "lf hid sim -r ",
             "Emulate one HID value until stopped.",
             "simulate", "Enter raw hex after -r, or use -w with --fc and --cn."),
)


def _option_value(tokens: list[str], *names: str) -> str | None:
    for index, token in enumerate(tokens):
        for name in names:
            if token == name:
                if index + 1 >= len(tokens) or tokens[index + 1].startswith("-"):
                    return None
                return tokens[index + 1]
            if name.startswith("--") and token.startswith(name + "="):
                return token[len(name) + 1:]
            if len(name) == 2 and name.startswith("-") and token.startswith(name) and len(token) > 2:
                return token[2:]
    return None


def _hex(value: str | None, *, length: int | None = None) -> bool:
    return bool(value and re.fullmatch(r"[0-9A-Fa-f]+", value) and
                (length is None and len(value) % 2 == 0 or length is not None and len(value) == length))


def _decimal(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"[0-9]+", value))


def _hid_value(tokens: list[str]) -> bool:
    raw = _option_value(tokens, "-r", "--raw")
    binary = _option_value(tokens, "--bin")
    encoded = _option_value(tokens, "--new")
    wiegand = _option_value(tokens, "-w", "--wiegand")
    if raw is not None:
        return _hex(raw)
    if binary is not None:
        return bool(re.fullmatch(r"[01]+", binary))
    if encoded is not None:
        return _hex(encoded)
    return bool(wiegand and _decimal(_option_value(tokens, "--fc")) and
                _decimal(_option_value(tokens, "--cn")))


def validate_workflow_command(workflow: Workflow, line: str) -> str:
    """Check a guided command before handing it to the persistent client.

    Optional upstream flags remain editable. This only checks the selected
    command path, one-command shape, and values essential to a writing or
    emulation action; the upstream parser validates every other argument.
    """
    if not isinstance(line, str):
        raise ValueError("Enter a Proxmark command.")
    command = line.strip()
    if not command or any(ord(char) < 32 or ord(char) == 127 for char in command):
        raise ValueError("Enter one printable Proxmark command.")
    if ";" in command or "&&" in command or "||" in command:
        raise ValueError("Run one command at a time in a guided workflow.")
    try:
        tokens = shlex.split(command)
    except ValueError as exc:
        raise ValueError("Close the quoted argument before running the command.") from exc
    path = workflow.command.split()
    if tokens[:len(path)] != path:
        raise ValueError(f"This workflow runs {workflow.command}. Open All commands for a different command.")
    args = tokens[len(path):]
    if workflow.key in {"em_clone", "em_sim"}:
        if not _hex(_option_value(args, "--id"), length=10):
            raise ValueError("Enter exactly 10 hexadecimal digits after --id.")
    elif workflow.key in {"hid_clone", "hid_sim"}:
        if not _hid_value(args):
            raise ValueError("Enter even-length raw hex after -r, or -w FORMAT with decimal --fc and --cn.")
    elif workflow.key == "indala_clone":
        raw = _option_value(args, "-r", "--raw")
        heden = _option_value(args, "--heden")
        if not (_hex(raw) or _decimal(heden) or
                (_decimal(_option_value(args, "--fc")) and _decimal(_option_value(args, "--cn")))):
            raise ValueError("Enter even-length raw hex after -r, or --heden, or decimal --fc and --cn.")
    elif workflow.key == "hid_brute":
        wiegand = _option_value(args, "-w", "--wiegand")
        field = _option_value(args, "--field")
        if not wiegand or field not in {"fc", "cn"}:
            raise ValueError("Enter -w FORMAT and --field fc or cn before starting the HID sequence.")
        other = "--cn" if field == "fc" else "--fc"
        if not _decimal(_option_value(args, other)):
            raise ValueError(f"Enter a decimal {other} to keep the other HID value fixed.")
    return command
