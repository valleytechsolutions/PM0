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
    category: str = "Advanced"

    @property
    def requires_confirmation(self) -> bool:
        return self.impact in {"write", "simulate", "test"}


WORKFLOW_CATEGORIES: tuple[str, ...] = (
    "Identify", "Read and save", "Capture", "Write", "Emulate", "Advanced",
)


# Command paths and examples are checked against the RRG client help. The
# running client's command catalog remains the authority when versions change.
WORKFLOWS: tuple[Workflow, ...] = (
    Workflow("lf_search", "Identify LF tag", "lf search", "lf search",
             "Search for a low-frequency tag and show the upstream decoder result.",
             "read", "Place one tag on the LF antenna.", "Identify"),
    Workflow("lf_em_watch", "Watch EM410x tags", "lf em 410x reader", "lf em 410x reader -@",
             "Continuously read EM410x tags until interrupted in the console.",
             "read", "Use Ctrl+C to stop the continuous reader.", "Identify"),
    Workflow("lf_hid_watch", "Watch HID tags", "lf hid watch", "lf hid watch",
             "Continuously read compatible HID tags until interrupted.",
             "read", "Use Ctrl+C to stop the continuous reader.", "Identify"),
    Workflow("hf_search", "Identify HF tag", "hf search", "hf search",
             "Search for a high-frequency tag with the upstream decoders.",
             "read", "Place one tag on the HF antenna.", "Identify"),
    Workflow("hf_14a_info", "Inspect ISO14443-A", "hf 14a info", "hf 14a info",
             "Show ISO14443-A card information without changing the card.",
             "read", "Place one card on the HF antenna.", "Identify"),
    Workflow("hf_14a_reader", "Watch ISO14443-A tags", "hf 14a reader", "hf 14a reader -@",
             "Continuously identify ISO14443-A cards until interrupted.",
             "read", "Use Ctrl+C to stop the continuous reader.", "Identify"),
    Workflow("mf_info", "Inspect Classic card", "hf mf info", "hf mf info",
             "Show MIFARE Classic card details and upstream magic-card checks.",
             "read", "Place one Classic card on the HF antenna.", "Identify"),
    Workflow("magic_cview", "Inspect magic card memory", "hf mf cview", "hf mf cview",
             "Read a compatible magic Classic card with the upstream client. Run hf mf info first to identify its capabilities.",
             "read", "Select --mini, --1k, --2k, or --4k to match the card; --gdm uses the alternate wakeup.", "Read and save"),
    Workflow("hf_sniff", "Capture HF traffic", "hf 14a sniff", "hf 14a sniff",
             "Capture ISO14443-A traffic between a card and reader.",
             "capture", "Use trace list -t 14a to inspect the resulting trace.", "Capture"),
    Workflow("hf_trace", "Review HF trace", "trace list", "trace list -t 14a -c",
             "Show the captured HF trace using the upstream decoder.",
             "read", "Run an HF capture first; -t 14a decodes ISO14443-A.", "Capture"),
    Workflow("hf_mf_list", "Decode Classic trace", "hf mf list", "hf mf list -1 -c",
             "Annotate a MIFARE Classic trace in the client buffer with the upstream decoder.",
             "read", "Load a .trace file first; remove -1 to download a fresh trace from the device.", "Capture"),
    Workflow("lf_sniff", "Capture LF signal", "lf sniff", "lf sniff",
             "Capture a low-frequency signal into the Proxmark sample buffer.",
             "capture", "Configure LF trigger and samples in the command editor if needed.", "Capture"),
    Workflow("data_samples", "Fetch LF samples", "data samples", "data samples -n 10000",
             "Fetch raw samples from the Proxmark into the client graph buffer after LF capture.",
             "read", "Choose 512 to 40000 samples with -n, or remove it to fetch the whole buffer.", "Capture"),
    Workflow("data_load", "Load saved LF samples", "data load", "data load -f ",
             "Load a saved sample file into the client graph buffer without a Proxmark.",
             "read", "Enter the saved filename after -f, then use Decode LF buffer.", "Capture"),
    Workflow("lf_search_buffer", "Decode LF buffer", "lf search", "lf search -1",
             "Search the client graph buffer for LF tags without using a connected Proxmark.",
             "read", "Load samples first with data load; -1 keeps this guide offline.", "Capture"),
    Workflow("trace_load", "Load saved HF trace", "trace load", "trace load -f ",
             "Load a saved .trace file into the client trace buffer without a Proxmark.",
             "read", "Enter the filename after -f, then review with Decode Classic trace.", "Capture"),
    Workflow("trace_save", "Save trace buffer", "trace save", "trace save -f ",
             "Download the Proxmark trace to a binary file for later analysis.",
             "capture", "Enter a filename after -f; add -1 to use the trace buffer.", "Capture"),
    Workflow("data_save", "Save LF samples", "data save", "data save -f ",
             "Save the low-frequency graph buffer after an LF capture.",
             "capture", "Enter a filename after -f; add --wave for a WAV file.", "Capture"),
    Workflow("iclass_reader", "Identify iCLASS", "hf iclass reader", "hf iclass reader",
             "Read iCLASS or PicoPass identity and card details.",
             "read", "Place one card on the HF antenna.", "Identify"),
    Workflow("iclass_dump", "Dump iCLASS", "hf iclass dump", "hf iclass dump",
             "Ask the upstream client to read card memory with available credentials.",
             "read", "Add -k or --ki if the card needs a debit key; inspect upstream output for the saved file.", "Read and save"),
    Workflow("classic_autopwn", "Classic key recovery", "hf mf autopwn", "hf mf autopwn",
             "Run upstream MIFARE Classic key recovery with PM0's key activity view.",
             "read", "Keep the card on the HF antenna during recovery.", "Read and save"),
    Workflow("mf_rdbl", "Read Classic block", "hf mf rdbl", "hf mf rdbl --blk ",
             "Read one MIFARE Classic block with the upstream client.",
             "read", "Enter a decimal block after --blk; add -k if authentication needs a key.", "Read and save"),
    Workflow("mf_rdsc", "Read Classic sector", "hf mf rdsc", "hf mf rdsc -s ",
             "Read one MIFARE Classic sector with the upstream client.",
             "read", "Enter a decimal sector after -s; add -k with a 6-byte key if required.", "Read and save"),
    Workflow("mf_dump", "Dump Classic card", "hf mf dump", "hf mf dump",
             "Save a MIFARE Classic memory dump with available keys.",
             "read", "Select --mini, --1k, --2k, or --4k if needed; add -f for a filename.", "Read and save"),
    Workflow("mf_view", "View Classic dump", "hf mf view", "hf mf view -f ",
             "Inspect a saved MIFARE Classic dump file using the upstream client, even offline.",
             "read", "Enter a .bin, .eml, or .json dump filename after -f.", "Read and save"),
    Workflow("magic_csave", "Save magic card dump", "hf mf csave", "hf mf csave -f ",
             "Read a compatible magic Classic card into a named dump file using the upstream client.",
             "read", "Enter a filename after -f; match the card size and wakeup mode shown by hf mf info.", "Read and save"),
    Workflow("mf_ndefread", "Read Classic NDEF", "hf mf ndefread", "hf mf ndefread",
             "Read NDEF data from a MIFARE Classic card.",
             "read", "Place a Classic NDEF card on the HF antenna.", "Read and save"),
    Workflow("mf_fchk", "Check Classic keys", "hf mf fchk", "hf mf fchk --1k",
             "Check default or supplied MIFARE Classic keys using the upstream client.",
             "read", "Add -f for a dictionary or -k for a specific 12-digit hex key.", "Read and save"),
    Workflow("mfu_info", "Inspect Ultralight", "hf mfu info", "hf mfu info",
             "Show Ultralight or NTAG details using the upstream client.",
             "read", "Place one Ultralight or NTAG card on the HF antenna.", "Identify"),
    Workflow("des_info", "Inspect DESFire card", "hf mfdes info", "hf mfdes info",
             "Show the upstream DESFire card identity and available information.",
             "read", "Place one DESFire card on the HF antenna.", "Identify"),
    Workflow("des_version", "Read DESFire version", "hf mfdes getversion", "hf mfdes getversion",
             "Request DESFire GetVersion and display the upstream card type details.",
             "read", "Add --dfname only when selecting a known ISO DF name.", "Identify"),
    Workflow("mfu_rdbl", "Read Ultralight page", "hf mfu rdbl", "hf mfu rdbl -b ",
             "Read one Ultralight or NTAG page.",
             "read", "Enter the decimal page number after -b.", "Read and save"),
    Workflow("mfu_dump", "Dump Ultralight tag", "hf mfu dump", "hf mfu dump",
             "Save Ultralight or NTAG memory with the upstream client.",
             "read", "Add -f for a filename; add -k if authentication is needed.", "Read and save"),
    Workflow("des_apps", "List DESFire applications", "hf mfdes lsapp", "hf mfdes lsapp",
             "List applications using the upstream DESFire command.",
             "read", "Authentication may be required; --no-auth works only when card settings permit it.", "Read and save"),
    Workflow("des_settings", "Inspect DESFire file", "hf mfdes getfilesettings",
             "hf mfdes getfilesettings --aid  --fid ",
             "Read the settings of one file within a named DESFire application.",
             "read", "Enter a 3-byte AID and 1-byte file ID; add authentication options if required.", "Read and save"),
    Workflow("des_read", "Read DESFire file", "hf mfdes read",
             "hf mfdes read --aid  --fid ",
             "Read one selected DESFire file with the upstream client.",
             "read", "Enter a 3-byte AID and 1-byte file ID; inspect file settings before reading.", "Read and save"),
    Workflow("mfu_ndefread", "Read Ultralight NDEF", "hf mfu ndefread", "hf mfu ndefread",
             "Read NDEF records from an Ultralight or NTAG card.",
             "read", "Place one NDEF card on the HF antenna.", "Read and save"),
    Workflow("hf_14a_ndefread", "Read ISO14443-A NDEF", "hf 14a ndefread", "hf 14a ndefread",
             "Read NDEF through the upstream ISO14443-A dispatcher.",
             "read", "Add -f to save raw NDEF data to a file.", "Read and save"),
    Workflow("em_clone", "Write EM410x copy", "lf em 410x clone", "lf em 410x clone --id ",
             "Encode an EM410x ID onto a supported writable tag.",
             "write", "Enter the 10-digit hex ID after --id; place a writable tag on LF.", "Write"),
    Workflow("hid_clone", "Write HID copy", "lf hid clone", "lf hid clone -r ",
             "Encode a HID value onto a supported writable tag.",
             "write", "Enter raw hex after -r, or use -w with --fc and --cn.", "Write"),
    Workflow("indala_clone", "Write Indala copy", "lf indala clone", "lf indala clone -r ",
             "Encode an Indala value onto a supported writable tag.",
             "write", "Enter raw hex after -r, or use --fc with --cn.", "Write"),
    Workflow("mf_wrbl", "Write Classic block", "hf mf wrbl", "hf mf wrbl --blk ",
             "Write 16 bytes to one MIFARE Classic block.",
             "write", "Enter --blk N and -d followed by exactly 32 hex digits.", "Write"),
    Workflow("mf_restore", "Restore Classic dump", "hf mf restore", "hf mf restore -f ",
             "Write a saved MIFARE Classic dump to a compatible target.",
             "write", "Enter the dump filename after -f and confirm the target card type.", "Write"),
    Workflow("magic_cload", "Load magic card dump", "hf mf cload", "hf mf cload -f ",
             "Write a saved Classic dump or emulator memory to a compatible magic card.",
             "write", "Enter -f FILE or replace it with --emu; check the target's magic type and memory size first.", "Write"),
    Workflow("magic_csetuid", "Set magic card UID", "hf mf csetuid", "hf mf csetuid -u ",
             "Change the UID of a compatible magic Classic card. This guide does not offer the wipe option.",
             "write", "Enter a 4- or 7-byte UID after -u; optional -a ATQA and -s SAK must be hex.", "Write"),
    Workflow("mf_ndefwrite", "Write Classic NDEF", "hf mf ndefwrite", "hf mf ndefwrite -d ",
             "Write raw NDEF bytes or a raw NDEF file to a Classic card.",
             "write", "Enter raw hex after -d or a filename after -f.", "Write"),
    Workflow("mfu_wrbl", "Write Ultralight page", "hf mfu wrbl", "hf mfu wrbl -b ",
             "Write a page to an Ultralight or NTAG card.",
             "write", "Enter -b PAGE -d HEX; data is 4 bytes or a 16-byte compatibility write.", "Write"),
    Workflow("mfu_restore", "Restore Ultralight dump", "hf mfu restore", "hf mfu restore -f ",
             "Write a saved Ultralight or NTAG dump to a compatible target.",
             "write", "Enter the dump filename after -f and confirm the target card.", "Write"),
    Workflow("mfu_ndefwrite", "Write Ultralight NDEF", "hf mfu ndefwrite", "hf mfu ndefwrite --text ",
             "Write text, URI, or raw NDEF data to an Ultralight or NTAG card.",
             "write", "Enter --text, --uri, --aar, -d raw hex, or -f filename.", "Write"),
    Workflow("hf_14a_ndefwrite", "Write ISO14443-A NDEF", "hf 14a ndefwrite", "hf 14a ndefwrite -d ",
             "Write NDEF through the upstream ISO14443-A dispatcher.",
             "write", "Enter even-length raw NDEF hex after -d or a filename after -f.", "Write"),
    Workflow("hf_14a_ndefformat", "Format ISO14443-A NDEF", "hf 14a ndefformat", "hf 14a ndefformat",
             "Format a supported ISO14443-A card for NDEF using the upstream client.",
             "write", "Confirm the writable target card; formatting changes its contents.", "Write"),
    Workflow("hid_brute", "HID brute-force", "lf hid brute",
             "lf hid brute -w H10301 --field cn --fc ",
             "Iterate HID card values against an authorized reader using the upstream command.",
             "test", "Enter a decimal facility code, then review the full command.", "Advanced"),
    Workflow("em_brute", "EM410x ID sequence", "lf em 410x brute", "lf em 410x brute -f ",
             "Simulate EM410x IDs from an explicit file using the upstream command.",
             "test", "Enter a filename after -f and review the IDs before starting.", "Advanced"),
    Workflow("em_sim", "Emulate EM410x", "lf em 410x sim", "lf em 410x sim --id ",
             "Emulate one EM410x value until stopped.",
             "simulate", "Enter the 10-digit hex ID after --id; use Ctrl+C to stop.", "Emulate"),
    Workflow("hid_sim", "Emulate HID", "lf hid sim", "lf hid sim -r ",
             "Emulate one HID value until stopped.",
             "simulate", "Enter raw hex after -r, or use -w with --fc and --cn.", "Emulate"),
    Workflow("indala_sim", "Emulate Indala", "lf indala sim", "lf indala sim --raw ",
             "Emulate one Indala credential until stopped.",
             "simulate", "Enter raw hex after --raw, or use --heden, or --fc with --cn.", "Emulate"),
    Workflow("hf_14a_sim", "Emulate ISO14443-A", "hf 14a sim", "hf 14a sim -t ",
             "Emulate a selected ISO14443-A tag type until stopped.",
             "simulate", "Enter a type from 1 to 15 after -t; add --uid if needed.", "Emulate"),
    Workflow("hf_14a_apdu", "Exchange ISO14443-A APDU", "hf 14a apdu", "hf 14a apdu -s -d ",
             "Send an explicit APDU to a selected ISO14443-A card.",
             "test", "Enter even-length APDU hex after -d; -s selects the card and this one-shot guide drops the field.", "Advanced"),
    Workflow("emv_reader", "Read EMV card", "emv reader", "emv reader",
             "Run the upstream EMV reader against a card on the HF antenna.",
             "read", "Place one compatible card on the HF antenna.", "Advanced"),
    Workflow("emv_search", "Inspect EMV applets", "emv search", "emv search -s -t",
             "Select a compatible card and show detected EMV application data.",
             "read", "Use -a to show APDU frames or -t for decoded TLV.", "Advanced"),
    Workflow("bwm_ble_status", "Inspect BWM Bluetooth", "pm5 bwm ble status", "pm5 bwm ble status",
             "Show the Proxmark 5 BWM Bluetooth radio, pairing, bond, and transmit-power settings.",
             "read", "Connect to a PM5 with BWM; the upstream output may include its passkey.", "Advanced"),
    Workflow("bwm_wifi_status", "Inspect BWM Wi-Fi", "pm5 bwm wifi status", "pm5 bwm wifi status",
             "Show the Proxmark 5 BWM Wi-Fi state, IP address, and modem sleep setting.",
             "read", "Connect to a PM5 with BWM over USB or an available radio link.", "Advanced"),
    Workflow("bwm_wifi_join", "Connect BWM Wi-Fi", "pm5 bwm wifi on", "pm5 bwm wifi on",
             "Join a Wi-Fi network from the Proxmark 5 BWM over an existing USB or BLE link.",
             "write", "Enter the network and password in PM0's masked guide. Default: TCP port 18888.", "Advanced"),
    Workflow("bwm_setcap", "Set BWM battery capacity", "pm5 bwm setcap", "pm5 bwm setcap --cap ",
             "Program the BWM fuel gauge for a replacement cell. This disrupts its learning cycle.",
             "write", "Enter the battery design capacity in mAh after --cap; run once after a battery change.", "Advanced"),
)


def workflows_by_category(category: str) -> tuple[Workflow, ...]:
    """Return the guides in one ordered menu category."""
    if category not in WORKFLOW_CATEGORIES:
        raise ValueError(f"Unknown workflow category: {category}")
    return tuple(workflow for workflow in WORKFLOWS if workflow.category == category)


def grouped_workflows() -> tuple[tuple[str, tuple[Workflow, ...]], ...]:
    """Return nonempty workflow groups in their small-screen menu order."""
    return tuple((category, guides) for category in WORKFLOW_CATEGORIES
                 if (guides := workflows_by_category(category)))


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


def _option_given(tokens: list[str], *names: str) -> bool:
    return any(token == name or
               (name.startswith("--") and token.startswith(name + "=")) or
               (len(name) == 2 and name.startswith("-") and
                token.startswith(name) and len(token) > 2)
               for token in tokens for name in names)


def _apdu_switch(tokens: list[str], short: str, long: str) -> bool:
    """Recognize RRG's combined APDU switches, such as ``-st`` or ``-sk``."""
    return _option_given(tokens, long) or any(
        re.fullmatch(r"-[skte]+", token) and short in token[1:] for token in tokens)


def _hex(value: str | None, *, length: int | None = None) -> bool:
    return bool(value and re.fullmatch(r"[0-9A-Fa-f]+", value) and
                (length is None and len(value) % 2 == 0 or length is not None and len(value) == length))


def _decimal(value: str | None) -> bool:
    return bool(value and re.fullmatch(r"[0-9]+", value))


def _indala_value(tokens: list[str]) -> bool:
    return bool(_hex(_option_value(tokens, "-r", "--raw")) or
                _decimal(_option_value(tokens, "--heden")) or
                (_decimal(_option_value(tokens, "--fc")) and
                 _decimal(_option_value(tokens, "--cn"))))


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
    if workflow.key == "bwm_wifi_join":
        raise ValueError("Use the masked BWM Wi-Fi guide for network credentials.")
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
    elif workflow.key in {"indala_clone", "indala_sim"}:
        if not _indala_value(args):
            raise ValueError("Enter even-length raw hex after -r, or --heden, or decimal --fc and --cn.")
    elif workflow.key == "hid_brute":
        wiegand = _option_value(args, "-w", "--wiegand")
        field = _option_value(args, "--field")
        if not wiegand or field not in {"fc", "cn"}:
            raise ValueError("Enter -w FORMAT and --field fc or cn before starting the HID sequence.")
        other = "--cn" if field == "fc" else "--fc"
        if not _decimal(_option_value(args, other)):
            raise ValueError(f"Enter a decimal {other} to keep the other HID value fixed.")
    elif workflow.key in {"mf_rdbl", "mf_wrbl"}:
        if not _decimal(_option_value(args, "--blk")):
            raise ValueError("Enter a decimal block number after --blk.")
        if workflow.key == "mf_wrbl" and not _hex(_option_value(args, "-d", "--data"), length=32):
            raise ValueError("Enter exactly 32 hexadecimal digits after -d for the 16-byte block.")
    elif workflow.key == "mf_rdsc":
        if not _decimal(_option_value(args, "-s", "--sec")):
            raise ValueError("Enter a decimal sector number after -s.")
        if _option_given(args, "-k", "--key") and not _hex(_option_value(args, "-k", "--key"), length=12):
            raise ValueError("Enter exactly 6 hexadecimal key bytes after -k.")
    elif workflow.key in {"mfu_rdbl", "mfu_wrbl"}:
        if not _decimal(_option_value(args, "-b", "--block")):
            raise ValueError("Enter a decimal page number after -b.")
        if workflow.key == "mfu_wrbl" and not any(
                _hex(_option_value(args, "-d", "--data"), length=length)
                for length in (8, 32)):
            raise ValueError("Enter 8 or 32 hexadecimal digits after -d for the Ultralight write.")
    elif workflow.key in {"des_settings", "des_read"}:
        if not _hex(_option_value(args, "--aid"), length=6):
            raise ValueError("Enter exactly 3 hexadecimal bytes after --aid.")
        if not _hex(_option_value(args, "--fid"), length=2):
            raise ValueError("Enter exactly 1 hexadecimal byte after --fid.")
    elif workflow.key in {"mf_restore", "mfu_restore", "mf_view", "magic_csave", "trace_save", "trace_load", "data_save", "data_load", "em_brute"}:
        if not _option_value(args, "-f", "--file"):
            raise ValueError("Enter a filename after -f.")
        if workflow.key == "magic_csave" and _option_given(args, "--emu"):
            raise ValueError("This guide saves a file; remove --emu to avoid changing emulator memory.")
    elif workflow.key == "lf_search_buffer":
        if not _option_given(args, "-1"):
            raise ValueError("Keep -1 to use the client buffer without a Proxmark.")
    elif workflow.key == "bwm_setcap":
        capacity = _option_value(args, "--cap")
        if not _decimal(capacity) or int(capacity) == 0:
            raise ValueError("Enter the replacement battery's positive design capacity in mAh after --cap.")
    elif workflow.key == "magic_cload":
        filename = _option_value(args, "-f", "--file")
        emulator = _option_given(args, "--emu")
        if bool(filename) == emulator:
            raise ValueError("Choose exactly one source: a filename after -f or --emu.")
    elif workflow.key == "magic_csetuid":
        uid = _option_value(args, "-u", "--uid")
        if not any(_hex(uid, length=length) for length in (8, 14)):
            raise ValueError("Enter a 4- or 7-byte hexadecimal UID after -u.")
        if _option_given(args, "-a", "--atqa") and not _hex(
                _option_value(args, "-a", "--atqa"), length=4):
            raise ValueError("Enter exactly 2 hexadecimal bytes after -a for ATQA.")
        if _option_given(args, "-s", "--sak") and not _hex(
                _option_value(args, "-s", "--sak"), length=2):
            raise ValueError("Enter exactly 1 hexadecimal byte after -s for SAK.")
        if _option_given(args, "-w", "--wipe"):
            raise ValueError("This guided UID change excludes wipe. Use All commands to inspect that option.")
    elif workflow.key in {"mf_ndefwrite", "hf_14a_ndefwrite"}:
        data = _option_value(args, "-d")
        filename = _option_value(args, "-f", "--file")
        if _option_given(args, "-d") and not _hex(data):
            raise ValueError("Enter even-length raw NDEF hex after -d.")
        if not (_hex(data) or filename):
            raise ValueError("Enter even-length raw NDEF hex after -d or a filename after -f.")
    elif workflow.key == "mfu_ndefwrite":
        data = _option_value(args, "-d", "--data")
        content = any(_option_value(args, option) for option in
                      ("--uri", "--text", "--aar", "-f", "--file"))
        if _option_given(args, "-d") and not _hex(data):
            raise ValueError("Enter even-length NDEF hex after -d.")
        if not (content or _hex(data)):
            raise ValueError("Enter --uri, --text, --aar, -f filename, or even-length NDEF hex after -d.")
    elif workflow.key == "hf_14a_apdu":
        if not _hex(_option_value(args, "-d", "--data")):
            raise ValueError("Enter even-length APDU hex after -d.")
        if not _apdu_switch(args, "s", "--select"):
            raise ValueError("This one-shot APDU guide must select the card with -s.")
        if _apdu_switch(args, "k", "--keep"):
            raise ValueError("This one-shot APDU guide drops the RF field; remove -k.")
    elif workflow.key == "hf_14a_sim":
        tag_type = _option_value(args, "-t", "--type")
        if not _decimal(tag_type) or not 1 <= int(tag_type) <= 15:
            raise ValueError("Enter an ISO14443-A simulation type from 1 to 15 after -t.")
        if _option_given(args, "-u", "--uid") and not any(
                _hex(_option_value(args, "-u", "--uid"), length=length)
                for length in (8, 14, 20)):
            raise ValueError("Enter a 4-, 7-, or 10-byte UID after --uid.")
    return command
