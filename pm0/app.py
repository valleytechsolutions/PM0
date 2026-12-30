"""PM0's keyboard-first interface for the Cardputer Zero framebuffer."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
import threading
from typing import Callable
from uuid import uuid4

from PIL import Image, ImageDraw, ImageFont

from . import __version__
from .apdu import MAX_APDU_BYTES, build_apdu_commands, normalize_apdu_hex, parse_apdu_response
from .apdu_templates import APDU_TEMPLATES
from .backend import BluetoothDevice, Connection, discover_usb, find_client, probe_usb_identity, usb_access, validate_endpoint
from .ble_bridge import BwmBridge
from .bwm_wifi import WifiJoinResult, WifiProcessGuard, run_bwm_wifi_join, validate_bwm_wifi_settings
from .classic_dump import ClassicDump, inspect_classic_file
from .iclass_dump import IclassDump, inspect_iclass_file
from .connections import (BluetoothLink, bluetooth_connection_choices,
                          connect_bluetooth, connect_or_discover_bluetooth,
                          pair_blueshark, pair_bwm, scan_bluetooth)
from .controls import HELP_SCREENS, controls_text
from .field_session import FieldSession
from .key_activity import KeyActivity, KeyActivitySnapshot
from .keys import Key, navigation
from .saved_cards import export_record, export_saved_file, list_saved_files, saved_file_directories
from .tag_records import (TagNotebook, TagRecord, clone_command, simulation_command,
                          compare_readback, readback_command)
from .theme import THEMES, Theme, load_theme, save_theme, settings_path
from .workflows import (WORKFLOWS, WORKFLOW_CATEGORIES, Workflow,
                        validate_workflow_command, workflows_by_category)


WIDTH, HEIGHT = 320, 170
MAX_CONSOLE_CAPTURE_BYTES = 32 * 1024 * 1024
_PROMPT_AT_END = re.compile(r"(?:^|\n)[ \t]*(?:\[[^\]\n]+\][ \t]*)?pm3[ \t]*-->[ \t]*\Z", re.I)
_TERMINAL_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
MENU = (
    "Connections",
    "All commands",
    "Console",
    "Key activity",
    "Field workflows",
    "APDU explorer",
    "Tag notebook",
    "Saved cards",
    "Quick actions",
    "Flash device",
    "Updates",
    "Files",
    "Themes",
    "Raw console capture",
    "System check",
    "Help & controls",
)
QUICK = (
    ("Hardware version", "hw version"),
    ("Hardware status", "hw status"),
    ("HF search", "hf search"),
    ("LF search", "lf search"),
    ("Antenna tune", "hw tune"),
)
KEY_WORKFLOWS = (
    ("Classic key recovery", "hf mf autopwn"),
    ("Classic fast key check", "hf mf fchk"),
    ("Classic key check", "hf mf chk"),
    ("MIFARE Plus key check", "hf mfp chk"),
    ("iCLASS key check", "hf iclass chk"),
)
CHANNELS = ("master", "stable", "prerelease")
UPDATE_OPTIONS = ("Channel", "Check + stage", "Import local bundle", "Activate staged", "Rollback previous")
LOCAL_BUNDLE_NAME = re.compile(r"pm0-bundle-[0-9a-f]{40}-arm64\.tar\.gz\Z")
FLASH_CHOICES = (
    ("RDV4 bootrom", "rdv4", "bootrom", False),
    ("RDV4 full image", "rdv4", "fullimage", False),
    ("RDV4 bootrom + full", "rdv4", "both", False),
    ("PM5 first USB setup", "pm5", "both", True),
    ("PM5 later full image", "pm5", "fullimage", False),
    ("PM5 bootrom only", "pm5", "bootrom", False),
    ("PM5 BWM module", "bwm", "upgrade", False),
    ("Generic PM3 bootrom", "pm3generic", "bootrom", False),
    ("Generic PM3 full image", "pm3generic", "fullimage", False),
    ("Generic PM3 both", "pm3generic", "both", False),
)


def _font(size: int, bold: bool = False):
    base = "/usr/share/fonts/truetype/dejavu/DejaVuSans"
    try:
        return ImageFont.truetype(base + ("-Bold.ttf" if bold else ".ttf"), size)
    except OSError:
        return ImageFont.load_default()


FONT = _font(11)
SMALL = _font(9)
TITLE = _font(12, True)


def _fit(draw: ImageDraw.ImageDraw, value: str, width: int, font=FONT) -> str:
    if draw.textlength(value, font=font) <= width:
        return value
    while value and draw.textlength(value + "…", font=font) > width:
        value = value[:-1]
    return value + "…"


def _wrap(draw: ImageDraw.ImageDraw, value: str, width: int, font=SMALL) -> list[str]:
    result: list[str] = []
    for line in value.replace("\r", "").split("\n"):
        if not line:
            result.append("")
            continue
        current = ""
        for word in line.split(" "):
            candidate = (current + " " + word).strip()
            if draw.textlength(candidate, font=font) <= width:
                current = candidate
                continue
            if current:
                result.append(current)
            current = ""
            while word and draw.textlength(word, font=font) > width:
                cut = len(word)
                while cut > 1 and draw.textlength(word[:cut], font=font) > width:
                    cut -= 1
                result.append(word[:cut])
                word = word[cut:]
            current = word
        result.append(current)
    return result


def config_path() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "pm0" / "connections.json"


def load_endpoints(path: Path) -> list[str]:
    candidates = [path]
    if not path.exists() and path.name == "connections.json" and path.parent.name == "pm0":
        candidates.append(path.parent.parent / "pm-zero" / "connections.json")
    for candidate in candidates:
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, list):
            continue
        endpoints: list[str] = []
        for value in data:
            try:
                endpoint = validate_endpoint(value)
            except (TypeError, ValueError):
                continue
            if endpoint not in endpoints:
                endpoints.append(endpoint)
        return endpoints
    return []


def save_endpoints(path: Path, endpoints: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(endpoints, indent=2) + "\n", encoding="utf-8")
    temporary.chmod(0o600)
    temporary.replace(path)


def workspace_path() -> Path:
    return Path.home() / "Documents" / "PM0"


def upstream_logs_path() -> Path:
    return Path.home() / ".proxmark3" / "logs"


class App:
    def __init__(self, *, discover: Callable = discover_usb, client=None, config=None,
                 theme_file=None, workspace=None, bundle_dirs=None):
        self.discover = discover
        self.client = client if client is not None else find_client()
        self.config = Path(config) if config is not None else config_path()
        self.theme_file = Path(theme_file) if theme_file is not None else settings_path()
        self.theme: Theme = load_theme(self.theme_file)
        self.workspace = Path(workspace) if workspace is not None else workspace_path()
        self.bundle_dirs = (tuple(Path(path) for path in bundle_dirs) if bundle_dirs is not None
                            else (self.workspace / "updates", Path.home() / "Downloads"))
        if not self.bundle_dirs:
            raise ValueError("At least one local bundle folder is required")
        self.endpoints = load_endpoints(self.config)
        self.verified_bluetooth_path = self.config.with_name("bluetooth-verified.json")
        self.verified_bluetooth = load_endpoints(self.verified_bluetooth_path)
        self.scanned = []
        self.bluetooth_candidates = []
        self.bluetooth_target = None
        self._bluetooth_cancel = threading.Event()
        self.bluetooth_setup_running = False
        self.connections: list[Connection] = []
        self.active: Connection | None = None
        self.menu_index = 0
        self.row_index = 0
        self.screen = "home"
        self.previous_screen = "home"
        self.output_title = ""
        self.output_text = ""
        self.output_lines: list[str] = []
        self.scroll = 0
        self.controls_lines: list[str] | None = None
        self.controls_scroll = 0
        self.entry = ""
        self.entry_kind = ""
        self.entry_back = "catalog_detail"
        self.bwm_wifi_ssid = ""
        self._bwm_wifi_password: str | None = None
        self.bwm_wifi_endpoint: str | None = None
        self._bwm_wifi_guard: WifiProcessGuard | None = None
        self.pending_pair_address = None
        self.bridge: BwmBridge | None = None
        self.catalog = None
        self.catalog_query = ""
        self.catalog_entries = []
        self.selected_command = None
        self.terminal = None
        self.terminal_port = None
        self.terminal_screen = None
        self.console_scroll = 0
        self._terminal_pending_command = False
        self._terminal_pending_output = ""
        self._terminal_pending_echo = ""
        self._terminal_pending_echo_seen = False
        self.key_activity = KeyActivity()
        self.key_activity_tracking = False
        self.key_row = 0
        self.apdu_hex = ""
        self.apdu_command = ""
        self.apdu_template_index = 0
        self.selected_workflow: Workflow | None = None
        self.workflow_category = WORKFLOW_CATEGORIES[0]
        self.workflow_category_index = 0
        self.workflow_index = 0
        self.pending_workflow_command: str | None = None
        self.workflow_return_screen = "workflow_detail"
        self.field_session: FieldSession | None = None
        self.field_expected_tag: TagRecord | None = None
        self.field_verification = "unverified"
        self.tag_store_error = None
        try:
            self.tag_notebook = TagNotebook(self.workspace / "tags" / "records.json",
                                            workspace_root=self.workspace)
            self.tag_notebook.load()
        except (OSError, ValueError) as exc:
            self.tag_store_error = str(exc)
            if not hasattr(self, "tag_notebook"):
                self.tag_notebook = TagNotebook(None)
        self.tag_index = 0
        self.pending_tag_action: TagRecord | None = None
        self.pending_verification_tag: TagRecord | None = None
        self.last_clone_tag: TagRecord | None = None
        self.tag_return_screen = "home"
        self.saved_file_path: Path | None = None
        self.classic_dump: ClassicDump | None = None
        self.classic_sector_index = 0
        self.classic_block_index = 0
        self.iclass_dump: IclassDump | None = None
        self.iclass_block_index = 0
        self.verify_return_screen = "tag_detail"
        self.flash_plan = None
        self.pending_flash_choice = None
        self.flash_session = None
        self.flash_log = ""
        self.flash_log_path = None
        self.verify_connections = []
        self.pending_bootloader = None
        self.pending_verify_port = None
        self.pending_start_port = None
        self.pending_start_serial = None
        self.pending_start_generation = None
        self.confirm_target = None
        self.staged_sha = None
        self.graphics = None
        self.graph = None
        self.picture = None
        self.graph_start = 0
        self.graph_span = None
        self.channel = "master"
        self.busy = False
        self.results: Queue = Queue()
        self.done = False
        self.file_dir = self.workspace
        self.file_root = self.workspace
        self.bundle_entries: list[Path] = []
        self.capture_path: Path | None = None
        self.capture_stream = None
        self.capture_bytes = 0
        self.refresh()
        try:
            from .flash_process import active_flash_workers

            active_flash = active_flash_workers()
        except (OSError, PermissionError):
            active_flash = ()
        if active_flash:
            self._show_output(
                "Flash still running",
                "A previous firmware write is still active. Keep the Proxmark and Cardputer powered; "
                "do not start another flash. Supervisor log: " + str(active_flash[0] / "events.jsonl") +
                ". After it finishes, reconnect and check hw version and hw status in Console.",
                back="home",
            )

    def refresh(self) -> None:
        previous = self.active.port if self.active else None
        usb = list(self.discover())
        saved = [Connection(port, port, port.split(":", 1)[0].lower()) for port in self.endpoints]
        scanned = [choice for item in self.scanned
                   for choice in bluetooth_connection_choices(item)
                   if choice.port not in self.endpoints]
        bridge = getattr(self, "bridge", None)
        transient = [bridge.connection] if bridge is not None and bridge.alive else []
        self.connections = usb + saved + scanned + transient
        self.active = next((item for item in self.connections if item.port == previous), None)

    def _screen(self, name: str, index: int = 0) -> None:
        if (self.screen in {"entry_bwm_wifi_ssid", "entry_bwm_wifi_password", "bwm_wifi_confirm"}
                and name not in {"entry_bwm_wifi_ssid", "entry_bwm_wifi_password", "bwm_wifi_confirm"}):
            self._clear_bwm_wifi_input()
        self.screen = name
        self.row_index = index
        self.scroll = 0
        if name == "console":
            self.console_scroll = 0

    def _open_controls(self) -> None:
        if self.busy or self.flash_session is not None:
            return
        measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        self.controls_lines = _wrap(measure, controls_text(self.screen), 300)
        self.controls_scroll = 0

    def _open_diagnostics(self) -> None:
        if self.busy:
            return
        from .diagnostics import collect_diagnostics
        self._show_output("System check", "Checking local setup and bundle status…", back="home")
        self._task("diagnostics", collect_diagnostics)

    def _page_selection(self, key: Key, count: int, *, page_size: int = 5,
                        attribute: str = "row_index") -> bool:
        """Move a list without wrapping, including empty and shortened lists."""
        if key.name not in {"LEFT", "RIGHT", "PAGEUP", "PAGEDOWN", "HOME", "END"}:
            return False
        last = max(0, count - 1)
        current = max(0, min(getattr(self, attribute), last))
        target = (0 if key == "HOME" else last if key == "END" else
                  current + (-page_size if key.name in {"LEFT", "PAGEUP"} else page_size))
        setattr(self, attribute, max(0, min(target, last)))
        return True

    def _show_output(self, title: str, body: str, *, back: str = "home",
                     screen: str = "output") -> None:
        self.previous_screen = back
        self.output_title, self.output_text = title, body
        measure = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        self.output_lines = _wrap(measure, body, 300)
        self._screen(screen)

    def _task(self, kind: str, action: Callable) -> None:
        if self.busy:
            return
        self.busy = True

        def worker():
            try:
                self.results.put((kind, action(), None))
            except Exception as exc:
                self.results.put((kind, None, str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _close_terminal(self) -> None:
        self.tag_notebook.flush()
        if self.field_session is not None:
            self.field_session.mark_unknown()
        if self.terminal is not None:
            self.terminal.close()
        self.terminal = None
        self.terminal_port = None
        self.terminal_screen = None
        self.console_scroll = 0
        self._terminal_pending_command = False
        self._terminal_pending_output = ""
        self._terminal_pending_echo = ""
        self._terminal_pending_echo_seen = False
        self.key_activity.reset()
        self.key_activity_tracking = False
        self.key_row = 0

    def close(self) -> None:
        self._bluetooth_cancel.set()
        self._clear_bwm_wifi_input()
        if self._bwm_wifi_guard is not None:
            self._bwm_wifi_guard.cancel()
            self._bwm_wifi_guard = None
        self._close_terminal()
        self._stop_console_capture()
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        if self.flash_session is not None:
            self.flash_session.close()
            self.flash_session = None
        if self.graphics is not None:
            self.graphics.close()
            self.graphics = None

    def _start_console_capture(self) -> Path:
        directory = self.workspace / "captures"
        if directory.is_symlink():
            raise OSError("The capture directory must not be a symbolic link")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory.chmod(0o700)
        filename = f"console-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:8]}.log"
        path = directory / filename
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            self.capture_stream = os.fdopen(descriptor, "wb", buffering=0)
        except Exception:
            os.close(descriptor)
            path.unlink(missing_ok=True)
            raise
        self.capture_path = path
        self.capture_bytes = 0
        return path

    def _stop_console_capture(self) -> Path | None:
        stream = self.capture_stream
        self.capture_stream = None
        if stream is not None:
            stream.close()
        return self.capture_path

    def _capture_console_output(self, value: str) -> str | None:
        if self.capture_stream is None:
            return None
        data = value.encode("utf-8")
        if self.capture_bytes + len(data) > MAX_CONSOLE_CAPTURE_BYTES:
            self._stop_console_capture()
            return "Raw capture reached its 32 MiB limit and stopped. The saved file remains in Files > captures."
        try:
            view = memoryview(data)
            while view:
                written = self.capture_stream.write(view)
                if written is None or written <= 0:
                    raise OSError("Console capture write made no progress")
                view = view[written:]
        except OSError as exc:
            self._stop_console_capture()
            return f"Raw capture stopped because the file could not be written: {exc}"
        self.capture_bytes += len(data)
        return None

    def _ensure_terminal(self) -> bool:
        if not self.client:
            self._show_output("Client missing", "Install a verified PM0 upstream bundle, then reopen the app.")
            return False
        port = self.active.port if self.active else None
        if self.terminal is not None and self.terminal_port == port and self.terminal.alive:
            return True
        self._close_terminal()
        try:
            from .terminal import TerminalScreen, TerminalSession
            from .graphics import GraphicsServer, default_socket_path

            self.workspace.mkdir(parents=True, exist_ok=True)
            if self.graphics is None:
                self.graphics = GraphicsServer(default_socket_path()).start()
            self.terminal_screen = TerminalScreen(cols=50, rows=8)
            self.terminal = TerminalSession.for_client(
                self.client, port, cwd=self.workspace,
                env={"PM0_GRAPH_SOCKET": str(self.graphics.path)},
                cols=50, rows=8,
            )
            self.terminal.start()
            self.terminal_port = port
            return True
        except Exception as exc:
            self._close_terminal()
            self._show_output("Connection failed", str(exc))
            return False

    def _run_command(self, command: str, *, workflow: Workflow | None = None,
                     expected_tag: TagRecord | None = None,
                     result_screen: str | None = None) -> None:
        if self._ensure_terminal():
            try:
                self.tag_notebook.begin_command(command)
                self.key_activity.reset(command)
                self.key_activity_tracking = self.key_activity.snapshot() is not None
                self.key_row = 0
                self.field_session = (FieldSession(
                    workflow.key if workflow is not None else None,
                    command, self.active.port if self.active else None,
                    label=workflow.label if workflow is not None else "Key activity",
                ) if workflow is not None or self.key_activity.snapshot() is not None else None)
                self.field_expected_tag = expected_tag
                self.field_verification = "unverified"
                self._terminal_command_sent(command)
                self.terminal.send_line(command)
                self._screen(result_screen or
                             ("key_activity" if self.key_activity.snapshot() is not None else
                              "field_activity" if workflow is not None else "console"))
            except Exception as exc:
                self._terminal_pending_command = False
                self._terminal_pending_output = ""
                self._terminal_pending_echo = ""
                self._terminal_pending_echo_seen = False
                self.key_activity.reset()
                self.key_activity_tracking = False
                self.field_session = None
                self.field_expected_tag = None
                self._show_output("Command failed", str(exc))

    def _terminal_command_sent(self, command: str | None = None) -> None:
        """Invalidate any old displayed prompt before sending a new line."""
        self._terminal_pending_command = True
        self._terminal_pending_output = ""
        self._terminal_pending_echo = re.sub(r"\s+", "", command) if command else ""
        self._terminal_pending_echo_seen = not bool(command)

    def _observe_terminal_prompt(self, chunk: str) -> None:
        if not self._terminal_pending_command:
            return
        clean = _TERMINAL_ANSI.sub("", chunk).replace("\r", "\n")
        accumulated = self._terminal_pending_output + clean
        if (self._terminal_pending_echo and
                self._terminal_pending_echo in re.sub(r"\s+", "", accumulated)):
            self._terminal_pending_echo_seen = True
        self._terminal_pending_output = accumulated[-8192:]
        text = self._terminal_pending_output
        prompt = _PROMPT_AT_END.search(text)
        before_prompt = text[:prompt.start()] if prompt is not None else ""
        if prompt is not None and before_prompt.strip() and self._terminal_pending_echo_seen:
            self._terminal_pending_command = False
            self._terminal_pending_output = ""
            self._terminal_pending_echo = ""
            self._terminal_pending_echo_seen = False

    def _terminal_at_prompt(self) -> bool:
        """Only send an explorer APDU when an existing client is idle."""
        if self._terminal_pending_command or self.terminal_screen is None:
            return False
        text = "\n".join(self.terminal_screen.lines()).rstrip()
        return bool(_PROMPT_AT_END.search(text))

    def _run_apdu(self, value: str) -> None:
        try:
            apdu_hex = normalize_apdu_hex(value)
            command = build_apdu_commands((apdu_hex,))[0]
        except ValueError as exc:
            self._show_output("Check APDU input", str(exc), back="apdu")
            return
        if self.active is None:
            self._show_output("Select a Proxmark", "Choose a USB or Bluetooth connection before sending an APDU.",
                              back="apdu")
            return
        workflow = next(item for item in WORKFLOWS if item.key == "hf_14a_apdu")
        if not self._guide_available(workflow, back="apdu"):
            return
        if self.terminal is not None and self.terminal.alive and not self._terminal_at_prompt():
            self._show_output("Client busy", "Wait for the upstream pm3 prompt before sending another APDU. "
                              "Use Console to inspect or interrupt the active command.", back="apdu")
            return
        self.apdu_hex = apdu_hex
        self.apdu_command = command
        self._run_command(command, workflow=workflow, result_screen="apdu_result")

    def _open_catalog(self) -> None:
        if self.catalog is not None:
            self._apply_catalog_query()
            self._screen("catalog")
            return
        if not self.client:
            self._show_output("Client missing", "Install a verified PM0 upstream bundle to browse its commands.")
            return
        self._show_output("Command catalog", "Reading the selected upstream client's command help and scripts…")

        def load():
            from .catalog import build_catalog, load_reconciled_catalog

            source = self.client.parent.parent
            cached = source / "pm0-catalog.json"
            return (load_reconciled_catalog(cached, source) if cached.is_file()
                    else build_catalog(self.client, source))

        self._task("catalog", load)

    def _guide_available(self, workflow: Workflow, *, back: str) -> bool:
        """Check the exact selected client's bundled command catalog."""
        if self.catalog is None:
            if not self.client:
                self._show_output("Client missing", "Install a verified upstream bundle before running a guide.",
                                  back=back)
                return False
            source = Path(self.client).parent.parent
            cached = source / "pm0-catalog.json"
            try:
                from .catalog import load_reconciled_catalog

                self.catalog = load_reconciled_catalog(cached, source)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self._show_output("Catalog unavailable",
                                  f"Could not read the selected client's command catalog: {exc}. "
                                  "Activate a verified PM0 bundle or use the raw console.", back=back)
                return False
        if self.catalog.get(workflow.command) is None:
            self._show_output("Unavailable command",
                              "The selected upstream client does not list this workflow command. "
                              "Browse All commands for this version.", back=back)
            return False
        return True

    def _clear_bwm_wifi_input(self) -> None:
        if self.entry_kind in {"bwm_wifi_ssid", "bwm_wifi_password"}:
            self.entry = ""
            self.entry_kind = ""
        self.bwm_wifi_ssid = ""
        self._bwm_wifi_password = None

    def _begin_bwm_wifi_guide(self) -> None:
        if self.busy or self.flash_session is not None:
            self._show_output("Client busy", "Finish the current operation before changing BWM Wi-Fi.",
                              back="workflow_detail")
            return
        if self.active is None:
            self._show_output("Select a Proxmark", "Choose a PM5 USB or direct BWM BLE connection first.",
                              back="workflow_detail")
            return
        selected = self.active.port
        if not (selected.startswith("/dev/serial/by-id/") or selected.startswith("ble:")):
            self._show_output("Use a stable link", "Choose the PM5 USB entry under /dev/serial/by-id or its direct BWM BLE address for Wi-Fi setup.",
                              back="workflow_detail")
            return
        if self.selected_workflow is None or not self._guide_available(self.selected_workflow,
                                                                        back="workflow_detail"):
            return
        self._clear_bwm_wifi_input()
        self.bwm_wifi_endpoint = None
        self.entry = ""
        self.entry_kind = "bwm_wifi_ssid"
        self._screen("entry_bwm_wifi_ssid")

    def _connect_bwm_wifi(self) -> None:
        selected = self.active.port if self.active is not None else None
        client = Path(self.client) if self.client else None
        ssid, password = self.bwm_wifi_ssid, self._bwm_wifi_password
        self._clear_bwm_wifi_input()
        if self.busy or self.flash_session is not None or selected is None or client is None:
            self._show_output("Wi-Fi setup blocked", "Choose a PM5 USB or direct BWM BLE connection and try again.",
                              back="workflow_detail")
            return
        if not (selected.startswith("/dev/serial/by-id/") or selected.startswith("ble:")):
            self._show_output("Wi-Fi setup blocked", "Choose the PM5 USB entry under /dev/serial/by-id or direct BWM BLE.",
                              back="workflow_detail")
            return
        try:
            self._close_terminal()
        except (OSError, RuntimeError):
            self._show_output("Wi-Fi setup blocked", "Could not release the current Proxmark session.",
                              back="workflow_detail")
            return
        self._show_output("Connecting BWM Wi-Fi", "Checking the live PM5 identity, then joining the network. This can take a minute.",
                          back="workflow_detail")
        guard = WifiProcessGuard()
        self._bwm_wifi_guard = guard

        def action() -> WifiJoinResult:
            try:
                from .flash import probe_device, usb_enumeration_generation

                if guard.cancelled:
                    return WifiJoinResult(False, None, "BWM Wi-Fi setup was cancelled")
                evidence = probe_device(client, selected)
                if guard.cancelled:
                    return WifiJoinResult(False, None, "BWM Wi-Fi setup was cancelled")
                if evidence.model != "pm5" or evidence.port != selected:
                    return WifiJoinResult(False, None, "The selected link did not identify a Proxmark 5; Wi-Fi was not changed")
                if selected.startswith("/dev/"):
                    current_usb = probe_usb_identity(selected)
                    current_generation = usb_enumeration_generation(selected)
                    if (not evidence.usb_serial or not evidence.usb_generation
                            or current_usb.serial != evidence.usb_serial
                            or current_generation != evidence.usb_generation):
                        return WifiJoinResult(False, None, "The PM5 USB identity changed; Wi-Fi was not changed")
                if guard.cancelled:
                    return WifiJoinResult(False, None, "BWM Wi-Fi setup was cancelled")
                return run_bwm_wifi_join(client, selected, ssid=ssid, password=password,
                                         guard=guard)
            except Exception:
                # Neither a probe exception nor upstream output is safe to
                # show alongside a credential-bearing command.
                return WifiJoinResult(False, None, "BWM Wi-Fi setup was blocked or failed; check the selected link and Wi-Fi status")

        self._task("bwm_wifi_join", action)

    @staticmethod
    def _guide_works_offline(workflow: Workflow, command: str) -> bool:
        if workflow.key in {"hf_trace", "data_save", "data_load", "trace_load", "mf_view"}:
            return True
        if workflow.key in {"trace_save", "hf_mf_list", "lf_search_buffer"}:
            return bool({"-1", "--buffer"} & set(command.split()))
        return False

    def _apply_catalog_query(self) -> None:
        if self.catalog is None:
            self.catalog_entries = []
        elif self.catalog_query:
            self.catalog_entries = self.catalog.search(self.catalog_query, limit=len(self.catalog.entries))
        else:
            self.catalog_entries = list(self.catalog.entries)

    def _scan_bluetooth(self) -> None:
        self._show_output("Bluetooth scan", "Scanning for BlueShark and PM5 BWM…")
        self._task("bluetooth", scan_bluetooth)

    def _auto_bluetooth(self) -> None:
        if self.busy:
            return
        if not self.client:
            self._show_output("Bluetooth unavailable", "Install an upstream client first.", back="devices")
            return
        self._close_terminal()
        self._stop_bridge()
        self._bluetooth_cancel.clear()
        self.bluetooth_target = None
        self.bluetooth_setup_running = True
        self._show_output("Connect Bluetooth", "BlueShark: BTpower ON; Battery ON if unplugged.\nPM5: power ON with BWM Bluetooth enabled.\nKeep it nearby and close other clients.", back="devices")
        verified = tuple(self.verified_bluetooth)
        client = self.client
        self._task("bluetooth_auto_scan", lambda: connect_or_discover_bluetooth(
            client, verified, cancelled=self._bluetooth_cancel.is_set,
            progress=lambda message: self.results.put(("bluetooth_progress", message, None))))

    def _connect_bluetooth(self, device, code: str | None = None) -> None:
        if self.busy or self._bluetooth_cancel.is_set():
            return
        if not self.client:
            self._show_output("Bluetooth unavailable", "Install an upstream client first.", back="devices")
            return
        self.bluetooth_target = device
        self.bluetooth_setup_running = True
        self._show_output("Connect Bluetooth", f"Connecting to {device.name}…", back="devices")
        client = self.client
        self._task("bluetooth_connect", lambda: connect_bluetooth(
            client, device, code=code, cancelled=self._bluetooth_cancel.is_set,
            progress=lambda message: self.results.put(("bluetooth_progress", message, None))))

    def _stop_bridge(self) -> None:
        bridge = self.bridge
        if bridge is None:
            return
        endpoint = bridge.connection.port if bridge.port is not None else None
        if endpoint is not None and self.terminal_port == endpoint:
            self._close_terminal()
        bridge.stop()
        self.bridge = None
        if endpoint is not None and self.active is not None and self.active.port == endpoint:
            self.active = None
        self.refresh()
        original = f"ble:{bridge.address}"
        if self.active is None:
            self.active = next((item for item in self.connections if item.port == original), None)

    def _start_bridge(self, address: str) -> None:
        if not self.client:
            self._show_output("Bridge unavailable", "Install a pinned upstream client first.", back="devices")
            return
        if self.busy:
            return
        self._stop_bridge()
        self._close_terminal()
        bridge = BwmBridge(self.client, address)
        self.bridge = bridge
        self._show_output("Starting BWM bridge", "Connecting the selected BWM over BLE and opening a local-only TCP endpoint…", back="devices")
        self._task("bridge_start", bridge.start)

    def _start_update(self, archive: Path | None = None) -> None:
        self._close_terminal()
        if archive is None:
            detail = f"Fetching a verified {self.channel} bundle. Firmware will not be flashed."
        else:
            detail = f"Checking local {archive.name} and its SHA-256 sidecar. Firmware will not be flashed."
        self._show_output("Updating client", detail, back="updates")

        def action():
            from . import updater

            return updater.update(channel=self.channel) if archive is None else updater.update(bundle_path=archive)

        self._task("update", action)

    def _prepare_flash(self, choice) -> None:
        if not self.active or not self.client:
            self._show_output("Flash unavailable", "Connect a device and install a matching upstream bundle first.", back="flash")
            return
        if (self.active.kind == "bridge" or
                (self.bridge is not None and self.bridge.alive
                 and self.active.port == self.bridge.connection.port)):
            self._show_output("Select a direct link", "The optional BLE bridge is for commands. Select USB or the direct ble: endpoint for guided flashing.", back="flash")
            return
        _, model, mode, first = choice
        port, client = self.active.port, Path(self.client)
        if model == "bwm":
            from .updater import active_bundle

            bundle = active_bundle()
            if (bundle is not None and bundle.client.resolve() == client.resolve()
                    and not bundle.manifest["profiles"]["pm5"].get("bwm")):
                self._show_output("BWM image unavailable",
                                  "This upstream release has no bundled BWM firmware image. "
                                  "Activate a verified master bundle for guided BWM upgrade.", back="flash")
                return
        self._close_terminal()
        self._show_output("Flash preflight", "Checking the active bundle and probing live hw version…", back="flash")

        def action():
            from .flash import prepare_flash, prepare_bwm_upgrade, probe_bwm_status, probe_device
            from .updater import active_bundle

            bundle = active_bundle()
            if bundle is None or bundle.client.resolve() != client.resolve():
                raise RuntimeError("Flashing requires the selected client from a verified PM0 bundle")
            legacy_bundle = bundle if model == "rdv4" and bundle.legacy_rdv4_probe is not None else None
            evidence = (probe_device(client, port, legacy_rdv4_bundle=legacy_bundle)
                        if legacy_bundle is not None else probe_device(client, port))
            if model == "bwm":
                return prepare_bwm_upgrade(bundle.path, port, evidence, probe_bwm_status(client, port))
            return prepare_flash(bundle.path, model, port, mode, evidence, first_flash=first)

        self._task("flash_plan", action)

    def _select_start_port(self) -> None:
        self.verify_connections = [item for item in self.discover() if item.kind == "usb"]
        if not self.verify_connections:
            self._show_output("Bootloader not found", "Reconnect the device in bootloader mode, then try again.", back="flash_confirm")
            return
        original_port = self.flash_plan.port if self.flash_plan else None
        index = next((i for i, item in enumerate(self.verify_connections)
                      if item.port == original_port), 0)
        self._screen("flash_start_select", index)

    def _start_flash(self, port: str, *, confirmed_same_device: bool = False) -> None:
        if self.flash_plan is None:
            return
        from .flash import revalidate_flash_start

        plan = self.flash_plan
        self._show_output("Final flash check", "Checking the selected device and all firmware hashes before writing…", back="flash")
        kind = "flash_start_confirmed" if confirmed_same_device else "flash_start_check"
        self._task(kind, lambda: revalidate_flash_start(plan, port))

    def _launch_flash(self, plan) -> None:
        try:
            from .flash import run_flash

            self.flash_plan = plan
            self.workspace.mkdir(parents=True, exist_ok=True)
            self.flash_log = ""
            self.flash_log_path = self.workspace / ("flash-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".log")
            self.flash_log_path.write_text(
                f"PM0 flash: {self.flash_plan.model} {self.flash_plan.mode}\n"
                f"Upstream SHA: {self.flash_plan.bundle.sha}\n"
                f"Endpoint: {self.flash_plan.port}\n\n", encoding="utf-8")
            self.flash_session = run_flash(self.flash_plan)
            self.flash_session.start()
            self._show_output("Flashing", "Detached supervisor is checking the bundle and live device before writing. "
                              "Follow displayed prompts. Keep USB and external power connected.", back="flash")
            self.screen = "flash_progress"
        except Exception as exc:
            self._show_output("Flash failed", str(exc), back="flash")

    def _record_flash_output(self, value: str) -> None:
        self.flash_log = (self.flash_log + value)[-12000:]
        if self.flash_log_path is not None:
            try:
                with self.flash_log_path.open("a", encoding="utf-8") as handle:
                    handle.write(value)
            except OSError:
                self.flash_log_path = None

    def _select_reconnect_port(self) -> None:
        self.verify_connections = [item for item in self.discover() if item.kind == "usb"]
        if not self.verify_connections:
            self._show_output("Reconnect device", "No USB serial candidate is present. Reconnect in bootloader mode and retry.", back="flash_progress")
            return
        index = next((i for i, item in enumerate(self.verify_connections)
                      if item.port == self.flash_session.active_port), 0)
        self._screen("flash_reconnect_select", index)

    def _continue_flash(self, port: str) -> None:
        if self.flash_session is None or self.flash_session.state != "awaiting_reconnect":
            return
        from .flash import probe_bootloader

        self._show_output("Checking reconnect", "Checking the selected USB port in bootloader mode…", back="flash")
        self.screen = "flash_progress"
        self._task("flash_reconnect", lambda: probe_bootloader(port))

    def _confirm_reconnect(self) -> None:
        if self.pending_bootloader is None or self.busy:
            return
        from .flash import probe_bootloader

        port = self.pending_bootloader.port
        self._show_output("Final reconnect check", "Checking USB identity again before the next image…", back="flash_progress")
        self._task("flash_reconnect_confirmed", lambda: probe_bootloader(port))

    def _select_verify_port(self) -> None:
        if self.flash_plan is None:
            return
        current_port = self.flash_session.active_port if self.flash_session else self.flash_plan.port
        if not current_port.startswith("/dev/"):
            self._verify_flash(current_port)
            return
        self.verify_connections = [item for item in self.discover() if item.kind == "usb"]
        if not self.verify_connections:
            self._show_output("Reconnect device", "No USB serial candidate is present. Reconnect the flashed device, then select verification again.", back="flash")
            self.screen = "flash_verify_pending"
            return
        index = next((i for i, item in enumerate(self.verify_connections)
                      if item.port == current_port), 0)
        self._screen("flash_verify_select", index)

    def _request_verify(self, port: str) -> None:
        if self.flash_plan is None or not port.startswith("/dev/"):
            self._verify_flash(port)
            return
        identity = probe_usb_identity(port)
        original = self.flash_plan.evidence.usb_serial
        if original and identity.serial:
            if original != identity.serial:
                self._show_output("Different USB device", "The reconnected USB serial differs from the flashed device.", back="flash_verify_pending")
                return
            self._verify_flash(port)
            return
        self.pending_verify_port = port
        self.confirm_target = "verify"
        body = (f"Original: {self.flash_plan.evidence.usb_product or 'Unknown product'} "
                f"/ {original or 'no serial'}\n"
                f"Reconnected: {identity.product or 'Unknown product'} / {identity.serial or 'no serial'}\n\n"
                "I confirm this is the same physical Proxmark. Press Enter to proceed or Esc to cancel.")
        self._show_output("Confirm device identity", body, back="flash_verify_pending")
        self.screen = "flash_same_device_confirm"

    def _verify_flash(self, port: str, *, confirmed_same_device: bool = False) -> None:
        if self.flash_plan is None:
            return
        if self.flash_session is None:
            return
        job = self.flash_session
        self._show_output("Verifying device", "Waiting for the reconnected device to answer hw version and hw status…", back="flash")
        self._task("flash_verify", lambda: job.verify_after_reconnect(port, confirmed_same_device=confirmed_same_device))

    def _activate_staged(self, *, offline: bool = False) -> None:
        from . import updater

        sha = self.staged_sha
        if sha is None:
            candidates = updater.staged_candidates()
            if candidates:
                sha = candidates[0][0]
        if sha is None:
            self._show_output("No staged client", "Check and stage a verified upstream bundle first.", back="updates")
            return
        if not offline and self.active is None:
            self._show_output("Offline activation", "No Proxmark is selected for a live handshake. Press Enter to select the staged client offline, or Esc to cancel.", back="updates")
            self.screen = "offline_activate_confirm"
            self.staged_sha = sha
            return
        port = None if offline else self.active.port
        self._close_terminal()
        self._show_output("Activating client", "Testing the staged client with hw version…" if port else "Selecting the staged client offline…", back="updates")
        self._task("activate", lambda: updater.activate_bundle(sha, port=port, explicit=offline))

    def tick(self) -> bool:
        changed = False
        try:
            while True:
                kind, value, error = self.results.get_nowait()
                if kind in {"bluetooth_progress", "bluetooth_auto_scan", "bluetooth_connect"}:
                    if self._bluetooth_cancel.is_set():
                        if kind != "bluetooth_progress":
                            self.busy = False
                            if self.bluetooth_setup_running:
                                self.bluetooth_setup_running = False
                                self._show_output("Bluetooth cancelled", "Connection setup stopped. No new connection was saved.", back="devices")
                                changed = True
                        continue
                    if kind == "bluetooth_progress":
                        self._show_output("Connect Bluetooth", value, back="devices")
                        changed = True
                        continue
                self.busy = False
                if kind == "bluetooth_auto_scan" and isinstance(value, BluetoothLink):
                    kind = "bluetooth_connect"
                if kind in {"bluetooth_auto_scan", "bluetooth_connect"}:
                    self.bluetooth_setup_running = False
                changed = True
                if error:
                    if kind == "bluetooth_connect":
                        self.active = None
                        hint = ("R retries. Enter changes the BlueShark PIN. S scans again; Esc returns."
                                if self.bluetooth_target.transport_hint == "bt" else
                                "R retries open BLE. If BWM pairing is enabled, Enter supplies its passkey. S scans again; Esc returns.")
                        self._show_output("Bluetooth not connected", error + "\n\n" + hint,
                                          back="devices", screen="bluetooth_retry")
                        continue
                    if kind == "bwm_wifi_join":
                        if self._bwm_wifi_guard is not None:
                            self._bwm_wifi_guard.cancel()
                            self._bwm_wifi_guard = None
                        self._clear_bwm_wifi_input()
                        self.bwm_wifi_endpoint = None
                        self._show_output("BWM Wi-Fi unavailable", "The private Wi-Fi action did not finish. Check the PM5 link and Wi-Fi status before retrying.",
                                          back="workflow_detail")
                        continue
                    if kind == "bridge_start":
                        self._stop_bridge()
                    if kind == "flash_start_confirmed":
                        self.pending_start_port = None
                        self.pending_start_serial = None
                        self.pending_start_generation = None
                    back = ("flash_verify_pending" if kind == "flash_verify" else
                            "flash_progress" if kind.startswith("flash_reconnect") else
                            "flash" if kind.startswith("flash_") else
                            "updates" if kind in {"update", "activate"} else
                            "devices" if kind in {"bluetooth", "bluetooth_auto_scan", "pair", "pair_bwm", "bridge_start"} else "home")
                    self._show_output(kind.replace("_", " ").title(), error, back=back)
                elif kind == "diagnostics":
                    from .diagnostics import format_diagnostics
                    self._show_output("System check", format_diagnostics(value), back="home")
                elif kind == "catalog":
                    self.catalog = value
                    self._apply_catalog_query()
                    self._screen("catalog")
                elif kind == "bwm_wifi_join":
                    self._bwm_wifi_guard = None
                    self._clear_bwm_wifi_input()
                    if isinstance(value, WifiJoinResult) and value.joined and value.endpoint:
                        self.bwm_wifi_endpoint = value.endpoint
                        self._show_output("BWM Wi-Fi connected",
                                          f"The PM5 reported a Wi-Fi address. Connect at {value.endpoint}. "
                                          "Press A to save this endpoint in Connections, or Esc to leave it unsaved.",
                                          back="workflow_detail", screen="bwm_wifi_result")
                    else:
                        self.bwm_wifi_endpoint = None
                        detail = ("The Wi-Fi action timed out. Check BWM Wi-Fi status before retrying."
                                  if isinstance(value, WifiJoinResult) and value.timed_out else
                                  "BWM Wi-Fi did not confirm an address. Check the PM5 link and Wi-Fi status.")
                        self._show_output("BWM Wi-Fi not confirmed", detail, back="workflow_detail")
                elif kind == "bluetooth_auto_scan":
                    self.bluetooth_candidates = value
                    self.scanned = value
                    self.refresh()
                    if len(value) == 1:
                        self._connect_bluetooth(value[0])
                    elif value:
                        self._screen("bluetooth_choose")
                    else:
                        self._show_output("No Proxmark found", "Turn on BlueShark BTpower or PM5 Bluetooth, move it nearby, then try Connect Bluetooth again. Renamed modules are available through Scan Bluetooth or Add endpoint.", back="devices")
                elif kind == "bluetooth_connect":
                    endpoint = value.connection.port
                    if endpoint not in self.endpoints:
                        self.endpoints.append(endpoint)
                        save_endpoints(self.config, self.endpoints)
                    if endpoint not in self.verified_bluetooth:
                        self.verified_bluetooth.append(endpoint)
                        save_endpoints(self.verified_bluetooth_path, self.verified_bluetooth)
                    self.refresh()
                    self.active = value.connection
                    self._show_output("Bluetooth connected", f"{value.connection.label}\nLive hardware identity verified.\n\nEnter opens Console. Esc returns Home.\nNo Internet connection needed.", back="home", screen="bluetooth_connected")
                elif kind == "bluetooth":
                    self.scanned = value
                    self.refresh()
                    self._show_output("Bluetooth scan", f"Found {len(value)} device(s). Open Connections to select one.", back="devices")
                elif kind in {"pair", "pair_bwm"}:
                    if value.paired:
                        transport = "ble" if kind == "pair_bwm" else "bt"
                        self._bluetooth_cancel.clear()
                        self._connect_bluetooth(BluetoothDevice(value.address,
                            "PM5 BWM" if transport == "ble" else "BlueShark", transport, True))
                    self.pending_pair_address = None
                    if not value.paired:
                        self._show_output("Bluetooth pairing", value.detail, back="devices")
                elif kind == "bridge_start":
                    if self.bridge is None or not self.bridge.alive or value.port != self.bridge.connection.port:
                        self._stop_bridge()
                        self._show_output("BWM bridge stopped", "The bridge closed before the local endpoint became ready.", back="devices")
                    else:
                        self.refresh()
                        self.active = next(item for item in self.connections if item.port == value.port)
                        self._show_output("BWM bridge ready", "Commands now use a local-only BLE bridge. Return to Connections and press B on this bridge or its BWM to stop it. Guided flashing requires a direct USB or ble: link.", back="devices")
                elif kind == "update":
                    self.staged_sha = value
                    self._show_output("Client staged", f"Verified upstream {str(value)[:12]} is ready. Select Activate staged to test it with the selected device. Firmware was not changed.", back="updates")
                elif kind == "activate":
                    self._close_terminal()
                    self._stop_bridge()
                    self.client = find_client()
                    self.catalog = None
                    self.catalog_entries = []
                    self.selected_command = None
                    self._show_output("Client activated", f"Selected upstream {value.sha[:12]}. Firmware was not changed.", back="updates")
                elif kind == "flash_plan":
                    self.flash_plan = value
                    body = "\n".join((f"{value.model.upper()} · {value.mode} · {value.port}", *value.instructions,
                                      "", "Up/Down review; Enter advances pages, then starts. Esc cancels."))
                    self._show_output("Flash preflight", body, back="flash")
                    self.screen = "flash_confirm"
                elif kind in {"flash_start_check", "flash_start_confirmed"}:
                    if value.needs_same_device_confirmation and kind != "flash_start_confirmed":
                        self.pending_start_port = value.plan.port
                        self.pending_start_serial = value.usb_serial
                        self.pending_start_generation = value.usb_generation
                        body = (f"Original: {self.flash_plan.evidence.usb_product or 'Unknown product'} "
                                f"/ {self.flash_plan.evidence.usb_serial or 'no serial'}\n"
                                f"Bootloader/current: {value.usb_product or 'Unknown product'} "
                                f"/ {value.usb_serial or 'no serial'}\n\n"
                                "I confirm this is the same physical Proxmark. Press Enter to recheck and flash, or Esc to cancel.")
                        self._show_output("Confirm flash target", body, back="flash_confirm")
                        self.screen = "flash_start_same_device_confirm"
                    else:
                        if (kind == "flash_start_confirmed" and self.pending_start_port
                                and (value.plan.port != self.pending_start_port
                                     or value.usb_serial != self.pending_start_serial
                                     or value.usb_generation != self.pending_start_generation)):
                            self._show_output("USB identity changed", "The USB endpoint, serial, or enumeration changed during final confirmation. Reprepare the flash plan.", back="flash")
                            self.pending_start_port = None
                            self.pending_start_serial = None
                            self.pending_start_generation = None
                            continue
                        self.pending_start_port = None
                        self.pending_start_serial = None
                        self.pending_start_generation = None
                        self._launch_flash(value.plan)
                elif kind == "flash_reconnect":
                    from .flash import requires_same_device_confirmation

                    original = self.flash_plan.evidence.usb_serial
                    try:
                        needs_confirmation = requires_same_device_confirmation(
                            self.flash_session.active_usb_generation, value)
                    except Exception as exc:
                        self._show_output("Reconnect blocked", str(exc), back="flash_progress")
                        continue
                    if needs_confirmation or not original or not value.serial:
                        self.pending_bootloader = value
                        self.confirm_target = "reconnect"
                        body = (f"Original: {self.flash_plan.evidence.usb_product or 'Unknown product'} "
                                f"/ {original or 'no serial'}\n"
                                f"Bootloader: {value.product} / {value.serial or 'no serial'}\n\n"
                                "USB reconnection could not be proved automatically. I confirm this is the same physical Proxmark. Press Enter to recheck and continue, or Esc to cancel.")
                        self._show_output("Confirm device identity", body, back="flash_progress")
                        self.screen = "flash_same_device_confirm"
                    else:
                        self._resume_flash(value)
                elif kind == "flash_reconnect_confirmed":
                    earlier = self.pending_bootloader
                    self.pending_bootloader = None
                    if (earlier is None or value.port != earlier.port
                            or value.serial != earlier.serial
                            or value.usb_generation != earlier.usb_generation):
                        self._show_output("USB identity changed", "The USB identity changed during final confirmation. Select the reconnected device again.", back="flash_progress")
                    else:
                        self._resume_flash(value, confirmed_same_device=True)
                elif kind == "flash_verify":
                    plan = self.flash_session.plan
                    is_bwm = plan.mode == "bwm"
                    is_pm5_core = plan.model == "pm5" and plan.mode in {"fullimage", "both"}
                    if is_pm5_core:
                        def check(name, matched):
                            result = "matched" if matched is True else "different" if matched is False else "unproved"
                            return f"{name}: {result}"

                        components = ([check("Bootrom", value.bootrom_match)] if plan.mode == "both" else [])
                        components += [check("OS", value.os_match), check("FPGA", value.fpga_match),
                                       check("BWM", value.bwm_match)]
                        core_verified = (value.os_match is True and value.fpga_match is True
                                         and (plan.mode != "both" or value.bootrom_match is True))
                        title = ("PM5 verified" if value.complete else
                                 "PM5 core verified" if core_verified and value.bwm_deferred else
                                 "PM5 checks incomplete")
                        detail = "Live hw version and hw status after flashing:\n" + "\n".join(components)
                        if value.bwm_deferred and value.bwm_match is not True:
                            if plan.bundle.manifest["profiles"]["pm5"].get("bwm"):
                                detail += ("\nBWM upgrade was deferred. Reinstall and charge the module above 50%, "
                                           "then use Flash device > BWM module upgrade.")
                            else:
                                detail += ("\nThis upstream release has no bundled BWM firmware image. "
                                           "Use a master bundle for guided BWM upgrade after charging above 50%.")
                        elif value.bwm_match is not True:
                            detail += "\nCheck BWM charge and run its separate guided upgrade if needed."
                        if value.fpga_match is not True:
                            detail += "\nInspect the FPGA result in hw version and the flash log."
                    elif value.revision_match is True:
                        title = ("RDV4 OS verified; bootrom unchanged" if getattr(plan, "legacy_fullimage", False) else
                                 "BWM verified" if is_bwm else "Firmware verified")
                        detail = (f"Live hw version and hw status responded on {value.port}; the OS revision matches the pinned fullimage. The bootrom was not written."
                                  if getattr(plan, "legacy_fullimage", False) else
                                  f"Live hw status on {value.port} reports the BWM image version in the pinned bundle."
                                  if is_bwm else
                                  f"Live hw version and hw status responded on {value.port}; the reported revision matches the pinned bundle.")
                    elif value.revision_match is False:
                        title = ("RDV4 OS revision mismatch" if getattr(plan, "legacy_fullimage", False) else
                                 "BWM version mismatch" if is_bwm else "Revision mismatch")
                        detail = (f"The BWM version reported on {value.port} differs from the bundled image. Inspect hw status before retrying."
                                  if is_bwm else
                                  f"The device responded on {value.port}, but its reported revision differs from the pinned bundle. "
                                  "Inspect hw version before using or retrying the device. "
                                  + ("The bootrom was not written." if getattr(plan, "legacy_fullimage", False) else ""))
                    else:
                        title = "Verification incomplete"
                        detail = (f"The BWM version on {value.port} could not be proved from hw status. Compare the running version with the bundled image."
                                  if is_bwm else
                                  f"The device responded on {value.port}, but the upstream output did not prove the pinned revision. "
                                  "Compare the running version with the intended image before accepting this flash.")
                    self._show_output(title, detail, back="flash")
                    self.flash_session.close()
                    self.flash_session = None
        except Empty:
            pass
        if self.bridge is not None and self.bridge.ready and not self.bridge.alive:
            self._stop_bridge()
            self._show_output("BWM bridge disconnected", "The BLE bridge lost its device connection. Select the BWM again or use direct ble:.", back="devices")
            changed = True
        if self.terminal is not None:
            capture_error = None
            for event in self.terminal.poll():
                changed = True
                if event.kind == "output":
                    self._observe_terminal_prompt(event.text)
                    capture_error = self._capture_console_output(event.text) or capture_error
                    if self.key_activity_tracking:
                        self.key_activity.feed(event.text)
                    if self.field_session is not None:
                        self.field_session.feed(event.text)
                        if self.tag_notebook.observe(self.field_session.command, event.text):
                            changed = True
                        if self.field_expected_tag is not None:
                            self.field_verification = (
                                compare_readback(self.field_expected_tag,
                                                 self.field_session.snapshot().raw_text,
                                                 read_command=self.field_session.command)
                                if self.field_session.at_prompt else "unverified")
                    if self.terminal_screen is not None:
                        previous_scroll_count = self.terminal_screen.scroll_count
                        self.terminal_screen.feed(event.text)
                        if self.console_scroll:
                            moved = self.terminal_screen.scroll_count - previous_scroll_count
                            self.console_scroll = min(len(self.terminal_screen.history), self.console_scroll + moved)
                elif event.kind == "exit":
                    self.terminal_port = None
                    self._terminal_pending_command = False
                    self._terminal_pending_output = ""
                    self._terminal_pending_echo = ""
                    self._terminal_pending_echo_seen = False
                    self.tag_notebook.flush()
                    if self.field_session is not None:
                        self.field_session.mark_unknown()
            if capture_error:
                self._show_output("Raw capture stopped", capture_error, back="console")
        if self.flash_session is not None:
            for event in self.flash_session.poll():
                changed = True
                if event.kind == "output":
                    self._record_flash_output(event.text)
                    self._show_output("Flashing", self.flash_log, back="flash")
                    self.screen = "flash_progress"
                elif event.kind == "awaiting_reconnect":
                    self._show_output("Reconnect required", self.flash_log + "\n\n" + event.text +
                                      "\nPress Enter to choose the same device's USB port.", back="flash")
                    self.screen = "flash_progress"
                elif event.kind in {"awaiting_verification", "awaiting_verification_unknown", "failure"}:
                    unknown = event.kind == "awaiting_verification_unknown"
                    title = ("BWM result unconfirmed" if unknown else
                             "Flash command finished" if event.kind == "awaiting_verification" else
                             "Flash command failed")
                    guidance = ("\nReconnect the PM5 and press Enter to read hw status. "
                                "Check the running BWM version before retrying."
                                if unknown else
                                "\nReconnect the device and press Enter to check hw version and hw status."
                                if event.kind == "awaiting_verification" else "")
                    self._show_output(title, self.flash_log + "\n\n" + event.text + guidance, back="flash")
                    if event.kind != "failure":
                        self.screen = "flash_verify_pending"
                    else:
                        self.flash_session.close()
                        self.flash_session = None
        if self.graphics is not None:
            for event in self.graphics.poll():
                changed = True
                if event.kind == "graph":
                    self.graph = event.graph
                    self.graph_start, self.graph_span = 0, None
                    self._screen("graph")
                elif event.kind == "picture":
                    self.picture = event.picture
                    self._screen("picture")
                elif event.kind == "hide_graph":
                    self.graph = None
                    if self.screen == "graph":
                        self._screen("console")
                elif event.kind in {"hide_pictures", "clear_pictures"}:
                    self.picture = None
                    if self.screen == "picture":
                        self._screen("console")
        return changed

    def _resume_flash(self, bootloader, *, confirmed_same_device: bool = False) -> None:
        try:
            self.flash_session.continue_after_reconnect(bootloader=bootloader,
                                                        confirmed_same_device=confirmed_same_device)
            self._show_output("Flashing", "Reconnected device checked. Starting the next firmware image…", back="flash")
            self.screen = "flash_progress"
        except Exception as exc:
            self._show_output("Reconnect blocked", str(exc), back="flash_progress")

    def handle(self, key: Key) -> None:
        if self.controls_lines is not None:
            if key.name in {"ESC", "ENTER"} or key.char == "?":
                self.controls_lines = None
                return
            key = navigation(key)
            last = max(0, len(self.controls_lines) - 8)
            if key == "HOME":
                self.controls_scroll = 0
            elif key == "END":
                self.controls_scroll = last
            elif key.name in {"UP", "DOWN", "LEFT", "RIGHT", "PAGEUP", "PAGEDOWN"}:
                step = 1 if key.name in {"UP", "DOWN"} else 8
                direction = -1 if key.name in {"UP", "LEFT", "PAGEUP"} else 1
                self.controls_scroll = max(0, min(last, self.controls_scroll + direction * step))
            return
        if self.screen.startswith("entry_"):
            self._handle_entry(key)
            return
        if self.screen == "console":
            self._handle_console(key)
            return
        if key.char == "?" and self.screen in HELP_SCREENS:
            self._open_controls()
            return
        if (key == "ESC" and self.screen == "output" and self.busy
                and self.bluetooth_setup_running):
            self._bluetooth_cancel.set()
            self._show_output("Cancelling Bluetooth", "Waiting for the current scan or hardware check to finish…", back="devices")
            return
        # C is a named Connections action. Handle it before the optional
        # F/X/Z/C letter-arrow aliases; the real Fn+Right key remains a page key.
        if self.screen == "devices" and key.char.lower() == "c":
            self._auto_bluetooth()
            return
        if self.screen == "apdu_result":
            if key == "ESC":
                self.field_session = None
                self.field_expected_tag = None
                self._screen("console")
            elif key == "CTRL_C" and self.terminal is not None and self.terminal.alive:
                self.terminal.interrupt()
            elif key.char.lower() == "s":
                self._save_field_session("apdu_result")
            elif key == "ENTER":
                self.field_session = None
                self.field_expected_tag = None
                self._screen("apdu")
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            elif key == "PAGEUP":
                self.scroll = max(0, self.scroll - 8)
            elif key == "PAGEDOWN":
                self.scroll += 8
            return
        if self.screen == "key_activity":
            snapshot = self.key_activity.snapshot()
            key_count = len(snapshot.keys) if snapshot is not None else 0
            if key == "ESC":
                self.key_activity_tracking = False
                self.field_session = None
                self.field_expected_tag = None
                self._screen("console")
            elif key == "CTRL_C" and self.terminal is not None and self.terminal.alive:
                self.terminal.interrupt()
            elif key.char.lower() == "s":
                self._save_field_session("key_activity")
            elif key in {"UP", "DOWN", "LEFT", "RIGHT", "PAGEUP", "PAGEDOWN"}:
                step = 2 if key in {"LEFT", "RIGHT", "PAGEUP", "PAGEDOWN"} else 1
                direction = -1 if key in {"UP", "LEFT", "PAGEUP"} else 1
                self.key_row = max(0, min(max(0, key_count - 1), self.key_row + direction * step))
            return
        if self.screen == "field_activity":
            if key == "ESC":
                self.tag_notebook.flush()
                self.field_session = None
                self.field_expected_tag = None
                self._screen("console")
            elif key == "CTRL_C" and self.terminal is not None and self.terminal.alive:
                self.terminal.interrupt()
            elif key.char.lower() == "s":
                self._save_field_session("field_activity")
            elif key.char.lower() == "n":
                self.tag_return_screen = "field_activity"
                self._screen("tags")
            elif key.char.lower() == "v" and self.field_session is not None \
                    and self.field_session.workflow_key in {"em_clone", "hid_clone", "indala_clone"} \
                    and self.last_clone_tag is not None:
                self._prepare_tag_verify(self.last_clone_tag, back="field_activity")
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            elif key == "PAGEUP":
                self.scroll = max(0, self.scroll - 8)
            elif key == "PAGEDOWN":
                self.scroll += 8
            return
        if self.screen == "tags":
            records = self._tag_records()
            if key == "ESC":
                self._screen(self.tag_return_screen)
            elif key.char.lower() == "s":
                self._save_tag_notebook("tags")
            else:
                nav = navigation(key)
                if nav == "UP" and records:
                    self.row_index = (self.row_index - 1) % len(records)
                elif nav == "DOWN" and records:
                    self.row_index = (self.row_index + 1) % len(records)
                elif nav.name in {"LEFT", "PAGEUP"} and records:
                    self.row_index = max(0, self.row_index - 5)
                elif nav.name in {"RIGHT", "PAGEDOWN"} and records:
                    self.row_index = min(len(records) - 1, self.row_index + 5)
                elif nav == "ENTER" and records:
                    self.tag_index = self.row_index
                    self._screen("tag_detail")
            return
        if self.screen == "tag_detail":
            records = self._tag_records()
            record = records[self.tag_index] if self.tag_index < len(records) else None
            if key == "ESC":
                self._screen("tags", self.tag_index)
            elif key.char.lower() == "s":
                self._save_tag_notebook("tag_detail")
            elif key.char.lower() == "x" and record is not None:
                self._export_tag_record(record)
            elif key.char.lower() == "c" and record is not None:
                self._open_tag_action(record, clone=True)
            elif key.char.lower() == "e" and record is not None:
                self._open_tag_action(record, clone=False)
            elif key.char.lower() == "v" and record is not None:
                self._prepare_tag_verify(record, back="tag_detail")
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            return
        if self.screen == "saved_cards":
            nav = navigation(key)
            if key == "ESC":
                self._screen("home")
            elif nav == "UP":
                self.row_index = (self.row_index - 1) % 2
            elif nav == "DOWN":
                self.row_index = (self.row_index + 1) % 2
            elif nav == "ENTER":
                if self.row_index == 0:
                    self.tag_return_screen = "saved_cards"
                    self._screen("tags")
                else:
                    self._screen("saved_files")
            return
        if self.screen == "saved_files":
            files = self._saved_files()
            nav = navigation(key)
            if key == "ESC":
                self._screen("saved_cards", 1)
            elif nav == "UP" and files:
                self.row_index = (self.row_index - 1) % len(files)
            elif nav == "DOWN" and files:
                self.row_index = (self.row_index + 1) % len(files)
            elif nav.name in {"LEFT", "PAGEUP"} and files:
                self.row_index = max(0, self.row_index - 5)
            elif nav.name in {"RIGHT", "PAGEDOWN"} and files:
                self.row_index = min(len(files) - 1, self.row_index + 5)
            elif nav == "ENTER" and files:
                self.saved_file_path = files[self.row_index]
                self._screen("saved_file_detail")
            return
        if self.screen == "saved_file_detail":
            if key == "ESC":
                self.classic_dump = None
                self.iclass_dump = None
                files = self._saved_files()
                index = files.index(self.saved_file_path) if self.saved_file_path in files else 0
                self._screen("saved_files", index)
            elif key.char.lower() == "i" and self.saved_file_path is not None:
                self._inspect_saved_classic(self.saved_file_path)
            elif key.char.lower() == "b" and self.saved_file_path is not None:
                self._inspect_saved_iclass(self.saved_file_path)
            elif key.char.lower() == "x" and self.saved_file_path is not None:
                self._export_saved_file(self.saved_file_path)
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            return
        if self.screen == "classic_sectors":
            dump = self.classic_dump
            if dump is None:
                self._screen("saved_file_detail")
                return
            nav = navigation(key)
            if key == "ESC":
                self.classic_dump = None
                self._screen("saved_file_detail")
            elif nav == "UP":
                self.classic_sector_index = max(0, self.classic_sector_index - 1)
            elif nav == "DOWN":
                self.classic_sector_index = min(len(dump.sectors) - 1, self.classic_sector_index + 1)
            elif nav.name in {"LEFT", "PAGEUP"}:
                self.classic_sector_index = max(0, self.classic_sector_index - 5)
            elif nav.name in {"RIGHT", "PAGEDOWN"}:
                self.classic_sector_index = min(len(dump.sectors) - 1, self.classic_sector_index + 5)
            elif nav == "ENTER":
                self.classic_block_index = 0
                self._screen("classic_block")
            return
        if self.screen == "classic_block":
            dump = self.classic_dump
            if dump is None:
                self._screen("saved_file_detail")
                return
            nav = navigation(key)
            if key == "ESC":
                self._screen("classic_sectors")
            elif nav.name in {"LEFT", "PAGEUP"}:
                self.classic_sector_index = max(0, self.classic_sector_index - 1)
                self.classic_block_index = min(self.classic_block_index,
                                               len(dump.sectors[self.classic_sector_index].blocks) - 1)
            elif nav.name in {"RIGHT", "PAGEDOWN"}:
                self.classic_sector_index = min(len(dump.sectors) - 1, self.classic_sector_index + 1)
                self.classic_block_index = min(self.classic_block_index,
                                               len(dump.sectors[self.classic_sector_index].blocks) - 1)
            elif nav == "UP":
                if self.classic_block_index:
                    self.classic_block_index -= 1
                elif self.classic_sector_index:
                    self.classic_sector_index -= 1
                    self.classic_block_index = len(dump.sectors[self.classic_sector_index].blocks) - 1
            elif nav == "DOWN":
                if self.classic_block_index < len(dump.sectors[self.classic_sector_index].blocks) - 1:
                    self.classic_block_index += 1
                elif self.classic_sector_index < len(dump.sectors) - 1:
                    self.classic_sector_index += 1
                    self.classic_block_index = 0
            return
        if self.screen == "iclass_blocks":
            dump = self.iclass_dump
            if dump is None:
                self._screen("saved_file_detail")
                return
            nav = navigation(key)
            if key == "ESC":
                self.iclass_dump = None
                self._screen("saved_file_detail")
            elif nav == "UP":
                self.iclass_block_index = max(0, self.iclass_block_index - 1)
            elif nav == "DOWN":
                self.iclass_block_index = min(dump.block_count - 1, self.iclass_block_index + 1)
            elif nav.name in {"LEFT", "PAGEUP"}:
                self.iclass_block_index = max(0, self.iclass_block_index - 5)
            elif nav.name in {"RIGHT", "PAGEDOWN"}:
                self.iclass_block_index = min(dump.block_count - 1, self.iclass_block_index + 5)
            elif nav == "ENTER":
                self._screen("iclass_block")
            return
        if self.screen == "iclass_block":
            dump = self.iclass_dump
            if dump is None:
                self._screen("saved_file_detail")
                return
            nav = navigation(key)
            if key == "ESC":
                self._screen("iclass_blocks")
            elif nav.name in {"LEFT", "PAGEUP"}:
                self.iclass_block_index = max(0, self.iclass_block_index - 5)
            elif nav.name in {"RIGHT", "PAGEDOWN"}:
                self.iclass_block_index = min(dump.block_count - 1, self.iclass_block_index + 5)
            elif nav == "UP":
                self.iclass_block_index = max(0, self.iclass_block_index - 1)
            elif nav == "DOWN":
                self.iclass_block_index = min(dump.block_count - 1, self.iclass_block_index + 1)
            return
        if self.screen == "tag_verify_confirm":
            if key == "ESC":
                self.pending_verification_tag = None
                self._screen(self.verify_return_screen)
            elif key == "ENTER" and self.pending_verification_tag is not None:
                if self.active is None:
                    self._show_output("Select a Proxmark", "Choose a connection before readback.",
                                      back=self.verify_return_screen)
                    return
                record = self.pending_verification_tag
                self.pending_verification_tag = None
                workflow = next(item for item in WORKFLOWS
                                if item.command == readback_command(record))
                if not self._guide_available(workflow, back=self.verify_return_screen):
                    return
                try:
                    self._close_terminal()
                except (OSError, RuntimeError) as exc:
                    self._show_output("Readback blocked", f"Could not end the prior client session: {exc}",
                                      back=self.verify_return_screen)
                    return
                self._run_command(workflow.command, workflow=workflow, expected_tag=record)
            return
        if self.screen == "flash_progress":
            if self.flash_session is None:
                return
            if key == "ENTER" and not self.busy:
                if self.flash_session.state == "awaiting_reconnect":
                    self._select_reconnect_port()
                elif self.flash_session.state == "running" and self.flash_session.awaiting_prompt:
                    try:
                        self.flash_session.send("\n")
                    except (OSError, RuntimeError) as exc:
                        self._show_output("Flash prompt unavailable", str(exc), back="flash_progress")
                        self.screen = "flash_progress"
                elif self.flash_session.state == "running":
                    self._show_output("Flashing", self.flash_log +
                                      "\n\nWait for the upstream confirmation prompt. Keep device and Cardputer power connected.",
                                      back="flash")
                    self.screen = "flash_progress"
            elif key == "CTRL_C":
                if self.flash_session.state == "running" and self.flash_session.awaiting_prompt:
                    try:
                        self.flash_session.interrupt()
                    except (OSError, RuntimeError) as exc:
                        self._show_output("Flash prompt unavailable", str(exc), back="flash_progress")
                        self.screen = "flash_progress"
                        return
                    self._show_output("Flash cancelled", "The upstream confirmation was declined. Check device state before retrying.", back="flash")
                    self.flash_session.close()
                    self.flash_session = None
                elif self.flash_session.state == "running":
                    self._show_output("Flashing", self.flash_log +
                                      "\n\nThe flasher is running. Keep device and Cardputer power connected until it finishes.",
                                      back="flash")
                    self.screen = "flash_progress"
                else:
                    self.flash_session.interrupt()
                    self._show_output("Flash cancelled", "No firmware image is being written. Check device state before retrying.", back="flash")
                    self.flash_session.close()
                    self.flash_session = None
            return
        if self.screen == "flash_verify_pending":
            if key == "ENTER" and not self.busy:
                self._select_verify_port()
            elif key == "ESC":
                self._screen("flash")
            return
        if self.screen == "flash_same_device_confirm":
            if key == "ESC":
                self.pending_bootloader = None
                self._screen("flash_progress" if self.confirm_target == "reconnect" else "flash_verify_pending")
            elif key == "ENTER":
                if self.confirm_target == "reconnect" and self.pending_bootloader is not None:
                    self._confirm_reconnect()
                elif self.confirm_target == "verify" and self.pending_verify_port:
                    self._verify_flash(self.pending_verify_port, confirmed_same_device=True)
                    self.pending_verify_port = None
            return
        if self.screen == "flash_start_same_device_confirm":
            if key == "ESC":
                self.pending_start_port = None
                self.pending_start_serial = None
                self.pending_start_generation = None
                self._screen("flash_confirm")
            elif key == "ENTER" and self.pending_start_port and not self.busy:
                self._start_flash(self.pending_start_port, confirmed_same_device=True)
            return
        if self.screen in {"graph", "picture"}:
            if key == "ESC":
                self._screen("console")
            elif self.screen == "graph" and self.graph is not None:
                count = len(self.graph.samples)
                span = self.graph_span or count
                if key == "LEFT":
                    self.graph_start = max(0, self.graph_start - max(1, span // 4))
                elif key == "RIGHT":
                    self.graph_start = min(max(0, count - span), self.graph_start + max(1, span // 4))
                elif key == "UP":
                    self.graph_span = max(32, span // 2)
                    self.graph_start = min(self.graph_start, max(0, count - self.graph_span))
                elif key == "DOWN":
                    self.graph_span = min(count, span * 2)
                    self.graph_start = min(self.graph_start, max(0, count - self.graph_span))
            return
        key = navigation(key)
        if self.screen == "home":
            if self._page_selection(key, len(MENU), page_size=6, attribute="menu_index"):
                return
            if key == "ESC":
                self.done = True
            elif key == "UP":
                self.menu_index = (self.menu_index - 1) % len(MENU)
            elif key == "DOWN":
                self.menu_index = (self.menu_index + 1) % len(MENU)
            elif key == "ENTER":
                item = MENU[self.menu_index]
                if item == "Connections":
                    self.refresh()
                    self._screen("devices", len(self.connections))
                elif item == "All commands":
                    self._open_catalog()
                elif item == "Console":
                    if self._ensure_terminal():
                        self._screen("console")
                elif item == "System check":
                    self._open_diagnostics()
                elif item == "Help & controls":
                    self._open_controls()
                elif item == "Key activity":
                    self._screen("key_workflows")
                elif item == "Field workflows":
                    self._screen("workflow_categories", self.workflow_category_index)
                elif item == "APDU explorer":
                    self._screen("apdu")
                elif item == "Tag notebook":
                    self.tag_return_screen = "home"
                    self._screen("tags")
                elif item == "Saved cards":
                    self._screen("saved_cards")
                elif item == "Quick actions":
                    self._screen("quick")
                elif item == "Flash device":
                    self._screen("flash")
                elif item == "Updates":
                    self._screen("updates")
                elif item == "Files":
                    self.file_dir = self.workspace
                    self.file_root = self.workspace
                    self._screen("files")
                elif item == "Raw console capture":
                    if self.capture_stream is None:
                        try:
                            path = self._start_console_capture()
                            self._show_output("Raw capture on",
                                              f"Saving subsequent console output to {path}. "
                                              "The upstream client also writes its normal session logs under ~/.proxmark3/logs. "
                                              "Return here to stop raw capture.", back="home")
                        except OSError as exc:
                            self._show_output("Raw capture unavailable", str(exc), back="home")
                    else:
                        path = self._stop_console_capture()
                        self._show_output("Raw capture saved",
                                          f"Saved {self.capture_bytes} bytes to {path}. "
                                          "The upstream client continues its normal session logging.", back="home")
                else:
                    self._screen("themes", next((i for i, value in enumerate(THEMES) if value.key == self.theme.key), 0))
        elif self.screen == "apdu":
            if key == "ESC":
                self._screen("home")
            elif key.char.lower() == "t":
                self._screen("apdu_templates", self.apdu_template_index)
            elif key == "ENTER":
                self.entry, self.entry_kind = self.apdu_hex, "apdu"
                self._screen("entry_apdu")
        elif self.screen == "apdu_templates":
            nav = navigation(key)
            if key == "ESC":
                self._screen("apdu")
            elif nav == "UP":
                self.apdu_template_index = max(0, self.apdu_template_index - 1)
            elif nav == "DOWN":
                self.apdu_template_index = min(len(APDU_TEMPLATES) - 1,
                                               self.apdu_template_index + 1)
            elif nav.name in {"LEFT", "PAGEUP"}:
                self.apdu_template_index = max(0, self.apdu_template_index - 5)
            elif nav.name in {"RIGHT", "PAGEDOWN"}:
                self.apdu_template_index = min(len(APDU_TEMPLATES) - 1,
                                               self.apdu_template_index + 5)
            elif nav == "ENTER":
                self._screen("apdu_template_detail")
        elif self.screen == "apdu_template_detail":
            if key == "ESC":
                self._screen("apdu_templates", self.apdu_template_index)
            elif key == "ENTER":
                self.entry = APDU_TEMPLATES[self.apdu_template_index].apdu_hex
                self.entry_kind = "apdu"
                self._screen("entry_apdu")
        elif self.screen == "bluetooth_choose":
            if self._page_selection(key, len(self.bluetooth_candidates)):
                return
            if key == "ESC":
                self._screen("devices")
            elif key == "UP" and self.bluetooth_candidates:
                self.row_index = (self.row_index - 1) % len(self.bluetooth_candidates)
            elif key == "DOWN" and self.bluetooth_candidates:
                self.row_index = (self.row_index + 1) % len(self.bluetooth_candidates)
            elif key == "ENTER" and self.bluetooth_candidates:
                self._connect_bluetooth(self.bluetooth_candidates[self.row_index])
        elif self.screen == "bluetooth_connected":
            if key == "ESC":
                self._screen("home")
            elif key == "ENTER" and self._ensure_terminal():
                self._screen("console")
        elif self.screen == "bluetooth_retry":
            if key == "ESC":
                self._screen("devices")
            elif key == "ENTER" and self.bluetooth_target:
                self.entry = "1234" if self.bluetooth_target.transport_hint == "bt" else "123456"
                self.entry_kind = "bluetooth_code"
                self._screen("entry_pin")
            elif key.char.lower() == "r" and self.bluetooth_target:
                self._connect_bluetooth(self.bluetooth_target)
            elif key.char.lower() == "s":
                self._auto_bluetooth()
        elif self.screen == "devices":
            options = self._device_options()
            if self._page_selection(key, len(options)):
                return
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(options)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(options)
            elif key == "ENTER":
                if self.row_index < len(self.connections):
                    selected = self.connections[self.row_index]
                    found = next((item for item in self.scanned if selected.port.endswith(item.address)), None)
                    if selected.kind == "bt" and found and not found.paired:
                        self.pending_pair_address = found.address
                        self.entry, self.entry_kind = "1234", "pin"
                        self._screen("entry_pin")
                    elif selected.kind in {"bt", "ble"}:
                        self._close_terminal()
                        self._stop_bridge()
                        self._bluetooth_cancel.clear()
                        self._connect_bluetooth(BluetoothDevice(
                            selected.port.split(":", 1)[1], selected.label, selected.kind,
                            found.paired if found else True))
                    else:
                        self._close_terminal()
                        if (self.bridge is not None and self.bridge.alive
                                and selected.port != self.bridge.connection.port):
                            self._stop_bridge()
                        self.active = selected
                        if selected.port not in self.endpoints and selected.kind not in {"usb", "bridge"}:
                            self.endpoints.append(selected.port)
                            save_endpoints(self.config, self.endpoints)
                        self._screen("home")
                elif options[self.row_index] == "Connect Bluetooth":
                    self._auto_bluetooth()
                elif options[self.row_index] == "Scan Bluetooth":
                    self._scan_bluetooth()
                elif options[self.row_index] == "Refresh USB":
                    self.refresh()
                elif options[self.row_index] == "Use offline console":
                    self._close_terminal()
                    self._stop_bridge()
                    self.active = None
                    self._screen("home")
                else:
                    self.entry, self.entry_kind = "", "endpoint"
                    self._screen("entry_endpoint")
            elif key.char.lower() == "p" and self.row_index < len(self.connections):
                selected = self.connections[self.row_index]
                if selected.kind == "ble":
                    self.pending_pair_address = selected.port[4:]
                    self.entry, self.entry_kind = "123456", "bwm_passkey"
                    self._screen("entry_pin")
            elif key.char.lower() == "b" and self.row_index < len(self.connections):
                selected = self.connections[self.row_index]
                if (self.bridge is not None and self.bridge.alive
                        and selected.port in {self.bridge.connection.port, f"ble:{self.bridge.address}"}):
                    self._stop_bridge()
                    self._show_output("BWM bridge stopped", "The local BLE bridge is closed.", back="devices")
                elif selected.kind == "ble":
                    self._start_bridge(selected.port[4:])
            elif key.char.lower() == "d" and self.row_index < len(self.connections):
                selected = self.connections[self.row_index]
                if selected.port in self.endpoints:
                    self.endpoints.remove(selected.port)
                    save_endpoints(self.config, self.endpoints)
                    if selected.port in self.verified_bluetooth:
                        self.verified_bluetooth.remove(selected.port)
                        save_endpoints(self.verified_bluetooth_path, self.verified_bluetooth)
                    self.refresh()
            elif key.char.lower() == "i" and self.row_index < len(self.connections):
                item = self.connections[self.row_index]
                if item.kind == "usb":
                    identity, access = probe_usb_identity(item.port), usb_access(item.port)
                    self._show_output("USB identity", f"{identity.product or 'Unknown product'}\n{identity.model_hint} ({identity.confidence})\n{access.detail}", back="devices")
        elif self.screen == "catalog":
            if self._page_selection(key, len(self.catalog_entries)):
                return
            if key == "ESC":
                self._screen("home")
            elif key == "UP" and self.catalog_entries:
                self.row_index = (self.row_index - 1) % len(self.catalog_entries)
            elif key == "DOWN" and self.catalog_entries:
                self.row_index = (self.row_index + 1) % len(self.catalog_entries)
            elif key == "ENTER" and self.catalog_entries:
                self.selected_command = self.catalog_entries[self.row_index]
                self._screen("catalog_detail")
            elif key.char.lower() == "s":
                self.entry, self.entry_kind = self.catalog_query, "search"
                self._screen("entry_search")
        elif self.screen == "catalog_detail":
            if key == "ESC":
                self._screen("catalog")
            elif (key == "ENTER" and self.selected_command
                  and self.selected_command.path == "pm5 bwm wifi on"
                  and self.selected_command.kind == "command"):
                guide = next(item for item in WORKFLOWS if item.key == "bwm_wifi_join")
                self.selected_workflow = guide
                self.workflow_category = "Advanced"
                self.workflow_category_index = WORKFLOW_CATEGORIES.index("Advanced")
                self.workflow_index = workflows_by_category("Advanced").index(guide)
                self._screen("workflow_detail")
                self._begin_bwm_wifi_guide()
            elif (key == "ENTER" and self.selected_command
                  and self.selected_command.script_execution != "library_only"):
                self.entry, self.entry_kind = self.selected_command.command_line, "command"
                self.entry_back = "catalog_detail"
                self._screen("entry_command")
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
        elif self.screen == "key_workflows":
            options = self._key_workflow_options()
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(options)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(options)
            elif key == "ENTER":
                if options[self.row_index][1] is None:
                    self._screen("key_activity")
                else:
                    self.entry, self.entry_kind = options[self.row_index][1], "command"
                    self.entry_back = "key_workflows"
                    self._screen("entry_command")
        elif self.screen == "workflow_categories":
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(WORKFLOW_CATEGORIES)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(WORKFLOW_CATEGORIES)
            elif key.name in {"PAGEUP", "LEFT"}:
                self.row_index = max(0, self.row_index - 5)
            elif key.name in {"PAGEDOWN", "RIGHT"}:
                self.row_index = min(len(WORKFLOW_CATEGORIES) - 1, self.row_index + 5)
            elif key == "ENTER":
                self.workflow_category_index = self.row_index
                self.workflow_category = WORKFLOW_CATEGORIES[self.row_index]
                self._screen("workflow_list")
        elif self.screen == "workflow_list":
            guides = workflows_by_category(self.workflow_category)
            if key == "ESC":
                self._screen("workflow_categories", self.workflow_category_index)
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(guides)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(guides)
            elif key.name in {"PAGEUP", "LEFT"}:
                self.row_index = max(0, self.row_index - 5)
            elif key.name in {"PAGEDOWN", "RIGHT"}:
                self.row_index = min(len(guides) - 1, self.row_index + 5)
            elif key == "ENTER":
                self.workflow_index = self.row_index
                self.selected_workflow = guides[self.row_index]
                self.workflow_return_screen = "workflow_detail"
                self.pending_tag_action = None
                self._screen("workflow_detail")
        elif self.screen == "workflow_detail":
            if key == "ESC":
                self._screen("workflow_list", self.workflow_index)
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            elif key == "PAGEUP":
                self.scroll = max(0, self.scroll - 8)
            elif key == "PAGEDOWN":
                self.scroll += 8
            elif key == "ENTER" and self.selected_workflow is not None:
                if self.selected_workflow.key == "bwm_wifi_join":
                    self._begin_bwm_wifi_guide()
                else:
                    self.entry = self.selected_workflow.prefill
                    self.entry_kind = "workflow_command"
                    self._screen("entry_workflow_command")
        elif self.screen == "bwm_wifi_confirm":
            if key == "ESC":
                self._clear_bwm_wifi_input()
                self._screen("workflow_detail")
            elif key == "ENTER":
                self._connect_bwm_wifi()
        elif self.screen == "bwm_wifi_result":
            if key == "ESC":
                self.bwm_wifi_endpoint = None
                self._screen("workflow_detail")
            elif key.char.lower() == "a" and self.bwm_wifi_endpoint is not None:
                endpoint = self.bwm_wifi_endpoint
                self.bwm_wifi_endpoint = None
                try:
                    if endpoint not in self.endpoints:
                        updated = [*self.endpoints, endpoint]
                        save_endpoints(self.config, updated)
                        self.endpoints = updated
                except OSError:
                    self._show_output("Endpoint not saved", "Could not save the reported Wi-Fi endpoint. It can be added later in Connections.",
                                      back="workflow_detail")
                    return
                self.refresh()
                self._show_output("BWM endpoint saved", f"Saved {endpoint} in Connections. Select it when you want to use PM5 over Wi-Fi.",
                                  back="workflow_detail")
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
        elif self.screen == "workflow_confirm":
            if key == "ESC":
                self.pending_workflow_command = None
                self.pending_tag_action = None
                self._screen(self.workflow_return_screen)
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            elif key == "ENTER" and self.pending_workflow_command is not None:
                command = self.pending_workflow_command
                self.pending_workflow_command = None
                if self.selected_workflow is not None and self.selected_workflow.impact == "write":
                    self.last_clone_tag = (self.pending_tag_action
                                           if self.pending_tag_action is not None
                                           and command == clone_command(self.pending_tag_action)
                                           else None)
                self.pending_tag_action = None
                self._run_command(command, workflow=self.selected_workflow)
        elif self.screen == "quick":
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(QUICK)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(QUICK)
            elif key == "ENTER":
                self._run_command(QUICK[self.row_index][1])
        elif self.screen == "flash":
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(FLASH_CHOICES)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(FLASH_CHOICES)
            elif key == "ENTER":
                choice = FLASH_CHOICES[self.row_index]
                if (self.active and (self.active.kind == "bridge" or
                                     (self.bridge is not None and self.bridge.alive
                                      and self.active.port == self.bridge.connection.port))):
                    self._prepare_flash(choice)
                elif (self.active and choice[1:3] == ("pm5", "fullimage")
                        and self.active.port.startswith(("ble:", "tcp:", "udp:"))):
                    self.pending_flash_choice = choice
                    self._show_output(
                        "PM5 first USB setup",
                        "Upstream requires the first full PM5 bootrom and fullimage flash over USB.\n\n"
                        "Has this exact PM5 completed that first USB setup?\n\n"
                        "Press Enter only if yes. Esc cancels.", back="flash")
                    self.screen = "flash_wireless_prior_confirm"
                else:
                    self._prepare_flash(choice)
        elif self.screen == "flash_wireless_prior_confirm":
            if key == "ESC":
                self.pending_flash_choice = None
                self._screen("flash")
            elif key == "ENTER" and self.pending_flash_choice is not None:
                choice = self.pending_flash_choice
                self.pending_flash_choice = None
                self._prepare_flash(choice)
        elif self.screen == "flash_confirm":
            if key == "ESC":
                self.flash_plan = None
                self._screen("flash")
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll = min(max(0, len(self.output_lines) - 8), self.scroll + 1)
            elif key == "ENTER":
                if self.flash_plan is not None:
                    last_page = max(0, len(self.output_lines) - 8)
                    if self.scroll < last_page:
                        self.scroll = min(last_page, self.scroll + 8)
                        return
                    if self.flash_plan.mode in {"bootrom", "both"} or getattr(self.flash_plan, "legacy_fullimage", False):
                        self._select_start_port()
                    else:
                        self._start_flash(self.flash_plan.port)
        elif self.screen == "flash_start_select":
            if key == "ESC":
                self._screen("flash_confirm")
            elif key == "UP" and self.verify_connections:
                self.row_index = (self.row_index - 1) % len(self.verify_connections)
            elif key == "DOWN" and self.verify_connections:
                self.row_index = (self.row_index + 1) % len(self.verify_connections)
            elif key == "ENTER" and self.verify_connections:
                self._start_flash(self.verify_connections[self.row_index].port)
        elif self.screen == "flash_verify_select":
            if key == "ESC":
                self._screen("flash_verify_pending")
            elif key == "UP" and self.verify_connections:
                self.row_index = (self.row_index - 1) % len(self.verify_connections)
            elif key == "DOWN" and self.verify_connections:
                self.row_index = (self.row_index + 1) % len(self.verify_connections)
            elif key == "ENTER" and self.verify_connections:
                self._request_verify(self.verify_connections[self.row_index].port)
        elif self.screen == "flash_reconnect_select":
            if key == "ESC":
                self._screen("flash_progress")
            elif key == "UP" and self.verify_connections:
                self.row_index = (self.row_index - 1) % len(self.verify_connections)
            elif key == "DOWN" and self.verify_connections:
                self.row_index = (self.row_index + 1) % len(self.verify_connections)
            elif key == "ENTER" and self.verify_connections:
                self._continue_flash(self.verify_connections[self.row_index].port)
        elif self.screen == "updates":
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(UPDATE_OPTIONS)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(UPDATE_OPTIONS)
            elif key == "ENTER":
                if self.row_index == 0:
                    self.channel = CHANNELS[(CHANNELS.index(self.channel) + 1) % len(CHANNELS)]
                elif self.row_index == 1:
                    self._start_update()
                elif self.row_index == 2:
                    try:
                        self.bundle_dirs[0].mkdir(parents=True, exist_ok=True)
                    except OSError as exc:
                        self._show_output("Local bundles unavailable", str(exc), back="updates")
                    else:
                        self.bundle_entries = self._local_bundles()
                        self._screen("bundle_picker")
                elif self.row_index == 3:
                    self._activate_staged()
                elif self.row_index == 4:
                    try:
                        from . import updater

                        sha = updater.rollback()
                        self._close_terminal()
                        self.client = find_client()
                        self.catalog = None
                        self.catalog_entries = []
                        self.selected_command = None
                        self._show_output("Rollback", f"Selected {sha[:12]}. Firmware was not changed.", back="updates")
                    except Exception as exc:
                        self._show_output("Rollback", str(exc), back="updates")
        elif self.screen == "bundle_picker":
            bundles = self.bundle_entries
            if self._page_selection(key, len(bundles)):
                return
            if key == "ESC":
                self._screen("updates", 2)
            elif key.char.lower() == "r":
                self.bundle_entries = self._local_bundles()
                self.row_index = min(self.row_index, max(0, len(self.bundle_entries) - 1))
            elif key == "UP" and bundles:
                self.row_index = (self.row_index - 1) % len(bundles)
            elif key == "DOWN" and bundles:
                self.row_index = (self.row_index + 1) % len(bundles)
            elif key == "ENTER" and bundles:
                archive = bundles[min(self.row_index, len(bundles) - 1)]
                sidecar = Path(str(archive) + ".sha256")
                if not self._bundle_has_sidecar(archive):
                    self._show_output("Missing checksum",
                                      f"Copy {sidecar.name} beside {archive.name}, then retry.",
                                      back="bundle_picker")
                else:
                    self._start_update(archive)
        elif self.screen == "offline_activate_confirm":
            if key == "ESC":
                self._screen("updates")
            elif key == "ENTER":
                self._activate_staged(offline=True)
        elif self.screen == "files":
            files = self._files()
            if self._page_selection(key, len(files)):
                return
            if key == "ESC":
                if self.file_dir == self.file_root:
                    self._screen("home")
                else:
                    self.file_dir = self.file_dir.parent
                    self.row_index = 0
            elif key.char.lower() == "l":
                self.file_root = upstream_logs_path()
                self.file_dir = self.file_root
                self.row_index = 0
            elif key.char.lower() == "w":
                self.file_root = self.workspace
                self.file_dir = self.file_root
                self.row_index = 0
            elif key == "UP" and files:
                self.row_index = (self.row_index - 1) % len(files)
            elif key == "DOWN" and files:
                self.row_index = (self.row_index + 1) % len(files)
            elif key == "ENTER" and files:
                selected = files[self.row_index]
                if selected.is_dir():
                    self.file_dir, self.row_index = selected, 0
                else:
                    try:
                        if selected.stat().st_size > 64 * 1024:
                            body = f"{selected}\n{selected.stat().st_size} bytes. Copy the full file with SSH or an SD card."
                        else:
                            body = selected.read_text(encoding="utf-8")
                    except UnicodeError:
                        body = f"{selected}\nBinary file; open from the upstream console."
                    except OSError as exc:
                        body = f"Could not read {selected}: {exc}"
                    self._show_output(selected.name, body, back="files")
        elif self.screen == "themes":
            if self._page_selection(key, len(THEMES)):
                return
            if key == "ESC":
                self._screen("home")
            elif key == "UP":
                self.row_index = (self.row_index - 1) % len(THEMES)
            elif key == "DOWN":
                self.row_index = (self.row_index + 1) % len(THEMES)
            elif key == "ENTER":
                self.theme = save_theme(THEMES[self.row_index].key, self.theme_file)
        elif self.screen == "output":
            if key == "ESC" and not self.busy:
                self._screen(self.previous_screen)
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll += 1
            elif key == "PAGEUP":
                self.scroll = max(0, self.scroll - 8)
            elif key == "PAGEDOWN":
                self.scroll += 8

    def _handle_console(self, key: Key) -> None:
        if key == "ESC":
            self._screen("home")
            return
        if key in {"UP", "PAGEUP"}:
            if self.terminal_screen is not None:
                self.console_scroll = min(len(self.terminal_screen.history),
                                          self.console_scroll + (1 if key == "UP" else 8))
            return
        if key in {"DOWN", "PAGEDOWN"}:
            self.console_scroll = max(0, self.console_scroll - (1 if key == "DOWN" else 8))
            return
        if key == "END" and self.console_scroll:
            self.console_scroll = 0
            return
        self.console_scroll = 0
        if self.terminal is None or not self.terminal.alive:
            return
        if key == "CTRL_C":
            self.terminal.interrupt()
        elif key == "CTRL_ESCAPE":
            self.terminal.send("\x1b")
        elif key == "TAB":
            self.terminal.send("\t")
        elif key == "BACKSPACE":
            self.terminal.send("\x7f")
        elif key == "ENTER":
            self._terminal_command_sent()
            try:
                self.terminal.send("\r")
            except Exception:
                self._terminal_pending_command = False
                self._terminal_pending_output = ""
                self._terminal_pending_echo = ""
                self._terminal_pending_echo_seen = False
                raise
        elif key in {"LEFT", "RIGHT"}:
            sequence = {"RIGHT": "C", "LEFT": "D"}[key.name]
            self.terminal.send("\x1b[" + sequence)
        elif key == "HOME":
            self.terminal.send("\x1b[H")
        elif key == "END":
            self.terminal.send("\x1b[F")
        elif key == "DELETE":
            self.terminal.send("\x1b[3~")
        elif len(key.name) == 6 and key.name.startswith("CTRL_") and "A" <= key.name[-1] <= "Z":
            self.terminal.send(chr(ord(key.name[-1]) - ord("A") + 1))
        elif key.char and ord(key.char[0]) >= 32:
            self.terminal.send(key.char)

    def _console_view_lines(self) -> list[str]:
        if self.terminal_screen is None:
            return ["Connecting…"]
        lines = self.terminal_screen.all_lines()
        offset = min(self.console_scroll, len(self.terminal_screen.history))
        end = len(lines) - offset
        return lines[max(0, end - 8):end]

    def _handle_entry(self, key: Key) -> None:
        if key == "ESC":
            if self.entry_kind in {"bwm_wifi_ssid", "bwm_wifi_password"}:
                self._clear_bwm_wifi_input()
                self._screen("workflow_detail")
                return
            if self.entry_kind == "bluetooth_code":
                self.entry = ""
            target = {"search": "catalog", "pin": "devices", "bwm_passkey": "devices", "bluetooth_code": "devices",
                      "endpoint": "devices", "command": self.entry_back,
                      "workflow_command": self.workflow_return_screen,
                      "apdu": "apdu"}.get(self.entry_kind, "home")
            self._screen(target)
        elif key == "BACKSPACE":
            self.entry = self.entry[:-1]
        elif key == "ENTER":
            if self.entry_kind == "bwm_wifi_ssid":
                ssid = self.entry
                try:
                    validate_bwm_wifi_settings(ssid, None)
                except ValueError as exc:
                    self._clear_bwm_wifi_input()
                    self._show_output("Check network name", str(exc), back="workflow_detail")
                    return
                self.bwm_wifi_ssid = ssid
                self.entry = ""
                self.entry_kind = "bwm_wifi_password"
                self._screen("entry_bwm_wifi_password")
                return
            if self.entry_kind == "bwm_wifi_password":
                password = self.entry if self.entry else None
                self.entry = ""
                try:
                    validate_bwm_wifi_settings(self.bwm_wifi_ssid, password)
                except ValueError as exc:
                    self._clear_bwm_wifi_input()
                    self._show_output("Check Wi-Fi input", str(exc), back="workflow_detail")
                    return
                self._bwm_wifi_password = password
                credential = "supplied; hidden" if password is not None else "none; open network"
                self._show_output("Connect BWM Wi-Fi",
                                  f"Network: {self.bwm_wifi_ssid}\nPassword: {credential}\nTCP port: 18888\n\n"
                                  "Enter to check live PM5 identity and connect, or Esc to cancel.",
                                  back="workflow_detail", screen="bwm_wifi_confirm")
                return
            value = self.entry.strip()
            if self.entry_kind == "search":
                self.catalog_query = value
                self._apply_catalog_query()
                self._screen("catalog")
            elif self.entry_kind == "endpoint":
                try:
                    endpoint = validate_endpoint(value)
                    if endpoint not in self.endpoints:
                        self.endpoints.append(endpoint)
                        save_endpoints(self.config, self.endpoints)
                    self.refresh()
                    self.active = next(item for item in self.connections if item.port == endpoint)
                    self._close_terminal()
                    self._screen("home")
                except (TypeError, ValueError) as exc:
                    self._show_output("Invalid endpoint", str(exc), back="devices")
            elif self.entry_kind == "bluetooth_code":
                self.entry = ""
                if self.bluetooth_target:
                    self._connect_bluetooth(self.bluetooth_target, value)
            elif self.entry_kind in {"pin", "bwm_passkey"}:
                address = self.pending_pair_address
                if not address:
                    self._show_output("Pairing cancelled", "Select a Bluetooth device again.", back="devices")
                    return
                if self.entry_kind == "bwm_passkey":
                    self._show_output("Pairing BWM", "Bonding the BWM over BLE…", back="devices")
                    self._task("pair_bwm", lambda: pair_bwm(address, value))
                else:
                    self._show_output("Pairing BlueShark", "Pairing over Bluetooth Classic…", back="devices")
                    self._task("pair", lambda: pair_blueshark(address, value))
            elif self.entry_kind == "command" and value:
                self._run_command(value)
            elif self.entry_kind == "apdu":
                self._run_apdu(value)
            elif self.entry_kind == "workflow_command" and self.selected_workflow is not None:
                workflow = self.selected_workflow
                try:
                    command = validate_workflow_command(workflow, value)
                except ValueError as exc:
                    self._show_output("Check workflow input", str(exc), back=self.workflow_return_screen)
                    return
                if self.active is None and not self._guide_works_offline(workflow, command):
                    self._show_output("Select a Proxmark", "Choose the USB or Bluetooth connection in Connections before running this workflow.", back=self.workflow_return_screen)
                    return
                if not self._guide_available(workflow, back=self.workflow_return_screen):
                    return
                if workflow.requires_confirmation:
                    self.pending_workflow_command = command
                    action = {"write": "change the target device or card", "simulate": "emulate a tag",
                              "test": "send an active command"}[workflow.impact]
                    self._show_output("Confirm field action", f"This will {action} using the selected Proxmark.\n\n{command}\n\nPress Enter to run; Esc cancels.", back=self.workflow_return_screen)
                    self.screen = "workflow_confirm"
                else:
                    self._run_command(command, workflow=workflow)
        elif (key.char and (self.entry_kind == "command" or
                            len(self.entry) < (MAX_APDU_BYTES * 3 if self.entry_kind == "apdu" else
                                               63 if self.entry_kind == "bwm_wifi_password" else 512))
              and ord(key.char[0]) >= 32):
            self.entry += key.char

    def _device_options(self) -> list[str]:
        return [item.label for item in self.connections] + ["Connect Bluetooth", "Refresh USB", "Scan Bluetooth", "Add endpoint", "Use offline console"]

    def _key_workflow_options(self) -> list[tuple[str, str | None]]:
        options: list[tuple[str, str | None]] = []
        if self.key_activity.snapshot() is not None:
            options.append(("View last activity", None))
        return options + list(KEY_WORKFLOWS)

    def _tag_records(self) -> list[TagRecord]:
        return sorted(self.tag_notebook.records, key=lambda item: item.last_seen, reverse=True)

    def _saved_file_dirs(self) -> tuple[Path, ...]:
        return saved_file_directories(Path.home(), self.workspace)

    def _saved_files(self) -> list[Path]:
        return list_saved_files(self._saved_file_dirs())

    def _inspect_saved_classic(self, source: Path) -> None:
        try:
            dump = inspect_classic_file(source, allowed_directories=self._saved_file_dirs())
        except (OSError, ValueError) as exc:
            self._show_output("Inspect unavailable", str(exc), back="saved_file_detail")
            return
        self.classic_dump = dump
        self.classic_sector_index = 0
        self.classic_block_index = 0
        self._screen("classic_sectors")

    def _inspect_saved_iclass(self, source: Path) -> None:
        try:
            dump = inspect_iclass_file(source, allowed_directories=self._saved_file_dirs())
        except (OSError, ValueError) as exc:
            self._show_output("Inspect unavailable", str(exc), back="saved_file_detail")
            return
        self.iclass_dump = dump
        self.iclass_block_index = 0
        self._screen("iclass_blocks")

    def _export_tag_record(self, record: TagRecord) -> None:
        try:
            path = export_record(record, self.workspace)
        except (OSError, ValueError) as exc:
            self._show_output("Export failed", str(exc), back="tag_detail")
        else:
            self._show_output("ID exported", f"PM0 observation: {path}\n"
                              "This is an identifier and its source evidence, not a memory dump.",
                              back="tag_detail")

    def _export_saved_file(self, source: Path) -> None:
        try:
            path, digest = export_saved_file(source, self._saved_file_dirs(), self.workspace)
        except (OSError, ValueError) as exc:
            self._show_output("Export failed", str(exc), back="saved_file_detail")
        else:
            self._show_output("File exported", f"Exact copy: {path}\nSHA-256: {digest}\n"
                              "The adjacent .sha256 file verifies its bytes. No card format conversion was made.",
                              back="saved_file_detail")

    def _save_tag_notebook(self, back: str) -> None:
        if self.tag_store_error is not None:
            self._show_output("Tag save blocked", "The existing notebook could not be loaded. Inspect its file in Files before saving new records: " + self.tag_store_error, back=back)
            return
        try:
            path = self.tag_notebook.save()
        except (OSError, ValueError) as exc:
            self._show_output("Tag save failed", str(exc), back=back)
        else:
            limit = " The 500-record limit was reached; later new IDs were not recorded." if self.tag_notebook.overflowed else ""
            self._show_output("Tags saved", f"Saved {len(self.tag_notebook.records)} tag records to {path}. The file may contain credential IDs.{limit}", back=back)

    def _save_field_session(self, back: str) -> None:
        if self.field_session is None:
            self._show_output("Nothing to save", "Run a field workflow first.", back=back)
            return
        try:
            session_path = self.field_session.save(self.workspace)
        except (OSError, ValueError) as exc:
            self._show_output("Session save failed", str(exc), back=back)
            return
        detail = (f"Session text: {session_path}\n"
                  "Use Tag notebook > S to save observed IDs. Binary trace and sample data need "
                  "upstream trace save or data save commands.")
        self._show_output("Field session saved", detail, back=back)

    def _open_tag_action(self, record: TagRecord, *, clone: bool) -> None:
        command = clone_command(record) if clone else simulation_command(record)
        if command is None:
            self._show_output("No supported command", "This record does not contain enough verified data for that action. Use All commands to inspect the upstream options.", back="tag_detail")
            return
        workflow = next((item for item in WORKFLOWS
                         if command == item.command or command.startswith(item.command + " ")), None)
        if workflow is None:
            self._show_output("No guided command", "This tag format has no matching guided workflow in the current PM0 build.", back="tag_detail")
            return
        self.selected_workflow = workflow
        self.workflow_return_screen = "tag_detail"
        self.pending_tag_action = record if clone else None
        self.entry = command
        self.entry_kind = "workflow_command"
        self._screen("entry_workflow_command")

    def _prepare_tag_verify(self, record: TagRecord, *, back: str) -> None:
        self.pending_verification_tag = record
        self.verify_return_screen = back
        if record.protocol == "ISO14443A":
            detail = ("Place one card on the HF antenna. Enter runs hf 14a reader and "
                      "compares its reported UID with this saved record. The current client "
                      "session will close first; finish its command before continuing. Esc cancels.")
        else:
            detail = ("Remove the original tag. Place only the candidate tag on the LF antenna. "
                      "Enter starts a fresh client session and runs lf search to compare its "
                      "reported ID. Finish the current command first; Esc cancels.")
        self._show_output("Read back tag ID", detail, back=back)
        self.screen = "tag_verify_confirm"

    def _files(self) -> list[Path]:
        try:
            return sorted(self.file_dir.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower()))[:500]
        except OSError:
            return []

    def _local_bundles(self) -> list[Path]:
        """List only exact-name archives in the two documented import folders."""
        found: list[tuple[float, int, Path]] = []
        for index, directory in enumerate(self.bundle_dirs):
            try:
                for path in directory.iterdir():
                    if (LOCAL_BUNDLE_NAME.fullmatch(path.name) and not path.is_symlink()
                            and path.is_file()):
                        try:
                            found.append((path.stat().st_mtime, -index, path))
                        except OSError:
                            continue
            except OSError:
                continue
        return [path for _, _, path in sorted(found, reverse=True)[:200]]

    @staticmethod
    def _bundle_has_sidecar(path: Path) -> bool:
        sidecar = Path(str(path) + ".sha256")
        return sidecar.is_file() and not sidecar.is_symlink()

    def render(self) -> Image.Image:
        t = self.theme
        image = Image.new("RGB", (WIDTH, HEIGHT), t.background)
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, WIDTH, 23), fill=t.panel)
        draw.rounded_rectangle((2, 1, 76, 22), radius=4, fill="#080808",
                               outline="#F5B72E", width=1)
        # A compact, pixel-aligned version of the three-point PM0 crown.
        draw.polygon(((6, 6), (12, 13), (17, 6), (22, 13), (28, 6),
                      (28, 19), (6, 19)), fill="#F5B72E")
        draw.line(((7, 15), (27, 15)), fill="#080808", width=2)
        draw.rectangle((30, 4, 72, 19), fill="#F5B72E")
        draw.text((34, 4), "PM0", font=TITLE, fill="#080808")
        status = self.active.label if self.active else "Offline"
        draw.text((83, 6), _fit(draw, status, 175, SMALL), font=SMALL, fill=t.muted)
        draw.text((269, 6), __version__, font=SMALL, fill=t.muted)
        if self.controls_lines is not None:
            self._title(draw, "Help & controls")
            visible = self.controls_lines[self.controls_scroll:self.controls_scroll + 8]
            for index, line in enumerate(visible):
                draw.text((8, 48 + 13 * index), line, font=SMALL, fill=t.text)
            self._footer(draw, "Arrows scroll/page  Esc returns")
            return image
        if self.screen == "home":
            choices = ["Stop raw capture" if item == "Raw console capture" and self.capture_stream is not None
                       else item for item in MENU]
            self._list(draw, choices, self.menu_index, top=30, row_height=19, visible=6, page_aligned=True)
            self._footer(draw, "Left/Right page  Enter  ? help")
        elif self.screen == "apdu":
            self._title(draw, "APDU explorer")
            lines = ["ISO14443-4 · one command at a time",
                     "RRG selects the card for each APDU.",
                     "Enter hex or press T for examples.",
                     "Selected: " + (self.active.label if self.active else "no Proxmark")]
            if self.apdu_hex:
                lines.append("Last: " + self.apdu_hex)
            self._text_lines(draw, _wrap(draw, "\n".join(lines), 300), top=48, visible=8)
            self._footer(draw, "Enter type  T examples  Esc home")
        elif self.screen == "apdu_templates":
            self._title(draw, "APDU examples")
            self._list(draw, [item.name for item in APDU_TEMPLATES],
                       self.apdu_template_index, top=47, row_height=20,
                       visible=5, page_aligned=True)
            self._footer(draw, "Left/Right page  Enter inspect")
        elif self.screen == "apdu_template_detail":
            item = APDU_TEMPLATES[self.apdu_template_index]
            self._title(draw, item.name)
            detail = (f"APDU: {item.apdu_hex}\n{item.description}\n\n"
                      "This sends one command. Some examples need application context "
                      "and may fail in single-command mode. Review and edit before sending.")
            self._text_lines(draw, _wrap(draw, detail, 300), top=47, visible=8)
            self._footer(draw, "Enter edit hex  Esc examples")
        elif self.screen == "apdu_result":
            self._title(draw, "APDU response")
            snapshot = (self.field_session.snapshot() if self.field_session is not None
                        and self.field_session.command == self.apdu_command else None)
            response = parse_apdu_response(snapshot.raw_text) if snapshot is not None else None
            lines = ["Request: " + self.apdu_hex]
            if response is None:
                lines.append("Waiting for an explicit upstream response")
            else:
                lines.extend(("Status: " + response.status_word +
                              (" · " + response.status_description if response.status_description else ""),
                              "Response: " + response.response_hex))
            lines.extend(("", "Raw upstream output:"))
            lines.extend(snapshot.lines if snapshot is not None else ("No output yet",))
            self._text_lines(draw, _wrap(draw, "\n".join(lines), 300), top=47, visible=8)
            self._footer(draw, "Enter another  S save  Esc raw")
        elif self.screen == "bluetooth_choose":
            self._title(draw, "Choose your Proxmark")
            labels = [f"{'BlueShark' if item.transport_hint == 'bt' else 'PM5 BWM'} · {item.address[-5:]}"
                      for item in self.bluetooth_candidates]
            self._list(draw, labels, self.row_index, top=47, row_height=20, visible=5, page_aligned=True)
            self._footer(draw, "Enter connect  Esc back")
        elif self.screen == "devices":
            self._title(draw, "Connections")
            self._list(draw, self._device_options(), self.row_index, top=47, row_height=20, visible=5, page_aligned=True)
            selected = self.connections[self.row_index] if self.row_index < len(self.connections) else None
            self._footer(draw, "Enter select  P pair  B bridge" if selected and selected.kind == "ble"
                         else "Enter select  B stop bridge" if selected and selected.kind == "bridge"
                         else "C connect BT  Enter  ? help")
        elif self.screen == "catalog":
            self._title(draw, f"Commands {len(self.catalog_entries)}" + (f" · {self.catalog_query}" if self.catalog_query else ""))
            names = [item.path if item.kind == "command" else f"{item.kind}: {item.path}" for item in self.catalog_entries]
            self._list(draw, names or ["No matching commands"], self.row_index, top=47, row_height=20,
                       visible=5, page_aligned=True)
            self._footer(draw, "S search  Left/Right page  Enter help")
        elif self.screen == "catalog_detail":
            item = self.selected_command
            self._title(draw, item.path if item else "Command")
            if item is None:
                details = ""
            else:
                availability = ("Available offline" if item.available_offline is True else
                                "Needs Proxmark connection" if item.available_offline is False else
                                "Offline use unverified")
                details = availability + "\n" + item.summary + "\n" + item.help_text
                if item.kind == "command" and item.path == "pm5 bwm wifi on":
                    details = ("Enter opens masked Wi-Fi setup. The raw upstream console echoes "
                               "password commands.\n" + details)
            lines = _wrap(draw, details, 300)
            self._text_lines(draw, lines, top=48, visible=8)
            self._footer(draw, "Library only  Up/Down help  Esc back" if item is not None
                         and item.script_execution == "library_only" else
                         "Enter masked setup  Up/Down help" if item is not None
                         and item.kind == "command" and item.path == "pm5 bwm wifi on" else
                         "Enter edit/run  Up/Down help")
        elif self.screen == "console":
            title = f"Console ↑{self.console_scroll}" if self.console_scroll else "Interactive console"
            self._title(draw, title)
            for index, line in enumerate(self._console_view_lines()):
                draw.text((8, 46 + index * 13), _fit(draw, line, 305, SMALL), font=SMALL, fill=t.text)
            self._footer(draw, "Up/Dn line  PgUp/Dn page  End live" if self.console_scroll else
                         "Up scroll  Ctrl+P/N hist  Esc home")
        elif self.screen == "key_activity":
            self._render_key_activity(draw)
        elif self.screen == "field_activity":
            snapshot = self.field_session.snapshot() if self.field_session is not None else None
            self._title(draw, snapshot.label if snapshot else "Field activity")
            if snapshot is None:
                lines = ["No active field workflow."]
            else:
                state = {"running": "Live output", "recorded": "Saved text",
                         "unknown": "Client closed"}.get(snapshot.status, "Output")
                lines = [f"{state} · {snapshot.bytes_seen} bytes", snapshot.summary]
                if self.field_expected_tag is not None:
                    lines.append("ID readback: " + self.field_verification)
                for finding in snapshot.findings:
                    if finding != snapshot.summary:
                        lines.append(finding)
                if snapshot.truncated:
                    lines.append("Session text limited to 256 KiB")
                if self.tag_notebook.overflowed:
                    lines.append("Tag notebook full: 500 records")
                lines.extend(("", *snapshot.lines[-5:]))
            self._text_lines(draw, _wrap(draw, "\n".join(lines), 300), top=48, visible=8)
            footer = ("S save text  V readback  N tags  Esc raw"
                      if snapshot is not None and snapshot.workflow_key in {"em_clone", "hid_clone", "indala_clone"}
                      and self.last_clone_tag is not None else
                      "S save text  N tags  Ctrl+C stop  Esc raw")
            self._footer(draw, footer)
        elif self.screen == "key_workflows":
            self._title(draw, "Key workflows")
            self._list(draw, [item[0] for item in self._key_workflow_options()], self.row_index,
                       top=47, row_height=20, visible=5)
            self._footer(draw, "Enter edit command  Esc home")
        elif self.screen == "workflow_categories":
            self._title(draw, "Field workflows")
            self._list(draw, [f"{category}  ({len(workflows_by_category(category))})"
                              for category in WORKFLOW_CATEGORIES], self.row_index,
                       top=47, row_height=20, visible=5, page_aligned=True)
            self._footer(draw, "Left/Right page  Enter category")
        elif self.screen == "workflow_list":
            self._title(draw, self.workflow_category)
            self._list(draw, [item.label for item in workflows_by_category(self.workflow_category)], self.row_index,
                       top=47, row_height=20, visible=5, page_aligned=True)
            self._footer(draw, "Left/Right page  Enter guide")
        elif self.screen == "workflow_detail":
            workflow = self.selected_workflow
            self._title(draw, workflow.label if workflow else "Workflow")
            if workflow is not None:
                details = (workflow.description + "\n\nExact RRG command: " + workflow.command +
                           "\n" + workflow.input_hint + "\n\nRuns on selected connection.")
                self._text_lines(draw, _wrap(draw, details, 300), top=48, visible=8)
            self._footer(draw, "Enter edit/run  Up/Down read")
        elif self.screen == "tags":
            title = ("Tag notebook !" if self.tag_store_error else
                     "Tag notebook · FULL" if self.tag_notebook.overflowed else "Tag notebook")
            self._title(draw, title)
            records = self._tag_records()
            if records:
                labels = [f"{record.protocol} {record.identifier} · {record.count}"
                          for record in records]
                self._list(draw, labels, self.row_index, top=47, row_height=20,
                           visible=5, page_aligned=True)
            else:
                draw.text((8, 55), "Saved tag file could not load." if self.tag_store_error
                          else "No tag records yet.", font=FONT, fill=t.muted)
                draw.text((8, 75), "Inspect it in Files." if self.tag_store_error
                          else "Run a tag read workflow.", font=FONT, fill=t.muted)
            self._footer(draw, "Save blocked; inspect Files" if self.tag_store_error else
                         "500-record limit  S save  Enter details" if self.tag_notebook.overflowed else
                         "S save  Left/Right page  Enter details")
        elif self.screen == "tag_detail":
            records = self._tag_records()
            record = records[self.tag_index] if self.tag_index < len(records) else None
            self._title(draw, record.protocol if record else "Tag")
            if record is not None:
                evidence = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", record.raw_output)
                evidence = "".join(char for char in evidence[-500:]
                                   if char in "\n\t" or ord(char) >= 32)
                details = (f"ID: {record.identifier}\nSeen: {record.count}\n"
                           f"Source: {record.source_command}\nEvidence: {evidence}\n"
                           f"Raw: {record.raw or 'not reported'}\nLast: {record.last_seen}\n\n")
                if record.protocol == "ISO14443A":
                    details += ("HF UID history only. Readback compares the UID from a fresh "
                                "ISO14443-A read; it does not verify card memory.")
                else:
                    details += ("Clone and emulate require the exact supported tag data. "
                                "Readback compares the ID reported by a new LF search.")
                self._text_lines(draw, _wrap(draw, details, 300), top=48, visible=8)
            self._footer(draw, "V readback  X export  S save" if record is not None
                         and record.protocol == "ISO14443A" else
                         "C clone  E emulate  V readback  X export")
        elif self.screen == "saved_cards":
            self._title(draw, "Saved cards")
            self._list(draw, ["Observed IDs", "RRG saved files"], self.row_index,
                       top=47, row_height=20, visible=5)
            self._footer(draw, "Enter browse  Esc back")
        elif self.screen == "saved_files":
            self._title(draw, "RRG saved files")
            files = self._saved_files()
            if files:
                self._list(draw, [path.name for path in files], self.row_index,
                           top=47, row_height=20, visible=5, page_aligned=True)
            else:
                draw.text((8, 55), "No saved files in default paths.", font=FONT, fill=t.muted)
                draw.text((8, 75), "Check RRG dump path or PM0/dumps.", font=SMALL, fill=t.muted)
            self._footer(draw, "Left/Right page  Enter inspect")
        elif self.screen == "saved_file_detail":
            path = self.saved_file_path
            self._title(draw, path.name if path else "Saved file")
            if path is not None:
                try:
                    size = path.stat().st_size
                    details = (f"Name: {path.name}\nBytes: {size}\nSource: {path}\n\n"
                               "X copies this file byte for byte to PM0/exports with a SHA-256 sidecar. "
                               "No card type or conversion is inferred from the filename.")
                except OSError as exc:
                    details = f"File unavailable: {exc}"
                self._text_lines(draw, _wrap(draw, details, 300), top=48, visible=8)
            self._footer(draw, "I Classic  B iCLASS  X export")
        elif self.screen == "classic_sectors":
            dump = self.classic_dump
            if dump is not None:
                self._title(draw, f"Classic {dump.candidate_layout} candidate")
                labels = [f"Sector {sector.number:02d} · blocks {sector.first_block}-{sector.trailer.number}"
                          for sector in dump.sectors]
                self._list(draw, labels, self.classic_sector_index, top=47,
                           row_height=20, visible=5, page_aligned=True)
                self._footer(draw, "Left/Right page  Enter blocks")
        elif self.screen == "classic_block":
            dump = self.classic_dump
            if dump is not None:
                sector = dump.sectors[self.classic_sector_index]
                block = sector.blocks[self.classic_block_index]
                self._title(draw, f"Sector {sector.number:02d} · block {block.number}")
                half = block.data[:8].hex(" ").upper(), block.data[8:].hex(" ").upper()
                lines = [f"{dump.candidate_layout} candidate · offset {block.offset}",
                         "Trailer bytes" if block.is_trailer else "Data bytes",
                         half[0], half[1],
                         "ASCII hidden for trailer" if block.is_trailer else
                         "ASCII: " + (block.ascii_preview or ""),
                         "Layout from file length only"]
                self._text_lines(draw, lines, top=48, visible=8)
                self._footer(draw, "Up/Down block  Left/Right sector")
        elif self.screen == "iclass_blocks":
            dump = self.iclass_dump
            if dump is not None:
                self._title(draw, "iCLASS raw candidate")
                labels = [f"Block {block.number:03d} · offset {block.offset}"
                          for block in dump.blocks]
                self._list(draw, labels, self.iclass_block_index, top=47,
                           row_height=20, visible=5, page_aligned=True)
                self._footer(draw, "Left/Right page  Enter bytes")
        elif self.screen == "iclass_block":
            dump = self.iclass_dump
            if dump is not None:
                block = dump.blocks[self.iclass_block_index]
                self._title(draw, f"iCLASS raw · block {block.number:03d}")
                lines = [f"Candidate · offset {block.offset}",
                         f"{dump.byte_length} bytes · {dump.block_count} blocks",
                         block.hex_bytes,
                         "No credential interpretation",
                         "File length does not prove a read"]
                self._text_lines(draw, lines, top=48, visible=8)
                self._footer(draw, "Up/Down block  Left/Right page")
        elif self.screen == "quick":
            self._title(draw, "Quick actions")
            self._list(draw, [label for label, _ in QUICK], self.row_index, top=47, row_height=20, visible=5)
            self._footer(draw, "Enter run  Esc back")
        elif self.screen == "flash":
            self._title(draw, "Flash device")
            self._list(draw, [item[0] for item in FLASH_CHOICES], self.row_index, top=47, row_height=20, visible=5)
            self._footer(draw, "USB recovery first  Enter preflight")
        elif self.screen in {"flash_start_select", "flash_verify_select", "flash_reconnect_select"}:
            self._title(draw, "Select bootloader USB" if self.screen == "flash_start_select" else "Select reconnected USB")
            self._list(draw, [item.label for item in self.verify_connections], self.row_index,
                       top=47, row_height=20, visible=5)
            self._footer(draw, "Confirm same device  Enter probe")
        elif self.screen in {"bluetooth_connected", "bluetooth_retry", "flash_confirm", "flash_progress", "flash_verify_pending", "flash_same_device_confirm", "flash_start_same_device_confirm", "flash_wireless_prior_confirm", "offline_activate_confirm", "workflow_confirm", "tag_verify_confirm", "bwm_wifi_confirm", "bwm_wifi_result", "output"}:
            self._title(draw, self.output_title)
            self._text_lines(draw, self.output_lines, top=48, visible=8)
            footer = "Up/Down review  Enter next/flash" if self.screen == "flash_confirm" else (
                ("Enter accept  Ctrl+C cancel" if self.flash_session is not None
                 and self.flash_session.awaiting_prompt else
                 "Wait for flasher  Keep power" if self.flash_session is not None
                 and self.flash_session.state == "running" else
                 "Enter reconnect  Ctrl+C cancel") if self.screen == "flash_progress" else
                "Enter check  Esc back" if self.screen == "flash_verify_pending" else
                "Enter confirm same device  Esc cancel" if self.screen in {"flash_same_device_confirm", "flash_start_same_device_confirm"} else
                "Enter connect  Esc cancel" if self.screen == "bwm_wifi_confirm" else
                "A save endpoint  Esc back" if self.screen == "bwm_wifi_result" else
                "Enter run  Esc cancel" if self.screen == "workflow_confirm" else
                "Enter readback  Esc cancel" if self.screen == "tag_verify_confirm" else
                "Enter yes  Esc cancel" if self.screen == "flash_wireless_prior_confirm" else
                "Enter select  Esc cancel" if self.screen == "offline_activate_confirm" else
                "Enter Console  Esc Home" if self.screen == "bluetooth_connected" else
                "R retry  Enter code  S scan  Esc back" if self.screen == "bluetooth_retry" else
                "Esc cancel setup  Up/Down scroll" if self.screen == "output" and self.busy and self.bluetooth_setup_running else
                "Please wait  Up/Down scroll" if self.screen == "output" and self.busy else
                "Up/Down scroll  Esc back")
            self._footer(draw, footer)
        elif self.screen == "updates":
            self._title(draw, "Upstream bundles")
            try:
                from . import updater
                state = updater.status()
            except Exception:
                state = "No installed bundle"
            draw.text((8, 48), _fit(draw, state.splitlines()[0], 302, SMALL), font=SMALL, fill=t.muted)
            options = [f"Channel: {self.channel}", *UPDATE_OPTIONS[1:]]
            self._list(draw, options, self.row_index, top=61, row_height=18, visible=5)
            self._footer(draw, "Enter select  Esc back")
        elif self.screen == "bundle_picker":
            self._title(draw, "Local upstream bundles")
            bundles = self.bundle_entries
            if bundles:
                labels = [("No SHA  " if not self._bundle_has_sidecar(path) else "")
                          + path.name[11:23] + " · " + path.parent.name for path in bundles]
                self._list(draw, labels, self.row_index, top=47, row_height=20, visible=5, page_aligned=True)
                self._footer(draw, "Left/Right page  R refresh  ? help")
            else:
                draw.text((8, 49), "Copy bundle + .sha256 to:", font=SMALL, fill=t.muted)
                draw.text((8, 66), "~/Documents/PM0/updates", font=SMALL, fill=t.text)
                draw.text((8, 83), "or ~/Downloads", font=SMALL, fill=t.text)
                self._footer(draw, "R refresh  Esc back")
        elif self.screen == "graph":
            self._title(draw, "Signal graph")
            if self.graph is not None:
                count = len(self.graph.samples)
                span = self.graph_span or count
                graph_image = self.graph.render(310, 103, start=self.graph_start, span=span,
                                                background=t.background, trace=t.accent)
                image.paste(graph_image, (5, 46))
            self._footer(draw, "Left/Right pan  Up/Down zoom")
        elif self.screen == "picture":
            self._title(draw, self.picture.title if self.picture else "Picture")
            if self.picture is not None:
                preview = self.picture.image()
                preview.thumbnail((310, 103))
                image.paste(preview, ((WIDTH - preview.width) // 2, 46 + (103 - preview.height) // 2))
            self._footer(draw, "Esc return to console")
        elif self.screen == "files":
            self._title(draw, "Files · " + self.file_dir.name)
            self._list(draw, [item.name + ("/" if item.is_dir() else "") for item in self._files()] or ["No files"],
                       self.row_index, top=47, row_height=20, visible=5, page_aligned=True)
            self._footer(draw, "Left/Right page  L logs  W files  ?")
        elif self.screen == "themes":
            self._title(draw, "Color themes")
            self._list(draw, [item.name + ("  [ON]" if item.key == self.theme.key else "") for item in THEMES],
                       self.row_index, top=47, row_height=20, visible=5, page_aligned=True)
            self._footer(draw, "Enter apply  Left/Right page  ? help")
        elif self.screen.startswith("entry_"):
            title = {"search": "Search commands", "endpoint": "Add endpoint", "pin": "BlueShark PIN",
                     "bwm_passkey": "BWM BLE passkey", "bluetooth_code": "Bluetooth pairing code", "command": "Exact command",
                     "workflow_command": "Workflow command", "apdu": "APDU hex",
                     "bwm_wifi_ssid": "BWM Wi-Fi network", "bwm_wifi_password": "BWM Wi-Fi password"}.get(self.entry_kind, "Input")
            self._title(draw, title)
            hint = {"endpoint": "bt:MAC · ble:MAC · tcp:IP:PORT", "pin": "Default PIN: 1234",
                    "bwm_passkey": "Six digits; factory key: 123456", "bluetooth_code": "Enter the module PIN or passkey",
                    "command": "Edit arguments, then Enter",
                    "workflow_command": "Fill required value, then Enter",
                    "apdu": "Hex bytes only · selects card · RF off after",
                    "bwm_wifi_ssid": "Enter the exact network name (32 bytes max)",
                    "bwm_wifi_password": "Masked · 8–63 ASCII · blank for open Wi-Fi"}.get(self.entry_kind, "")
            draw.text((8, 50), _fit(draw, hint, 303, SMALL), font=SMALL, fill=t.muted)
            draw.rounded_rectangle((5, 68, 315, 135), radius=4, fill=t.panel)
            visible_entry = "*" * len(self.entry) if self.entry_kind in {"bwm_wifi_password", "bluetooth_code"} else self.entry
            lines = _wrap(draw, visible_entry + "▌", 295, FONT)
            for index, line in enumerate(lines[-3:]):
                draw.text((11, 75 + 17 * index), line, font=FONT, fill=t.text)
            self._footer(draw, "Enter confirm  Esc cancel")
        return image

    def _render_key_activity(self, draw: ImageDraw.ImageDraw) -> None:
        """Show only facts parsed from the selected upstream command's PTY output."""
        self._title(draw, "Key activity")
        snapshot: KeyActivitySnapshot | None = self.key_activity.snapshot()
        if snapshot is None:
            draw.text((8, 54), "No tracked key command yet.", font=FONT, fill=self.theme.muted)
            draw.text((8, 73), "Run one from All commands.", font=FONT, fill=self.theme.muted)
            self._footer(draw, "Esc raw console")
            return

        t = self.theme
        mode = {
            "classic_autopwn": "Classic autopwn",
            "classic_fchk": "Classic fchk",
            "classic_chk": "Classic chk",
            "mfp_chk": "MIFARE Plus chk",
            "iclass_chk": "iCLASS chk",
        }[snapshot.kind]
        draw.rounded_rectangle((7, 47, 111, 64), radius=4, fill=t.selected, outline=t.border)
        draw.text((12, 50), _fit(draw, mode, 95, SMALL), font=SMALL, fill=t.accent)
        draw.text((119, 49), _fit(draw, snapshot.phase, 193, SMALL), font=SMALL, fill=t.text)

        if snapshot.progress is not None:
            progress = snapshot.progress
            description = f"{progress.label}  {progress.done}/{progress.total}"
            draw.text((8, 67), _fit(draw, description, 263, SMALL), font=SMALL, fill=t.muted)
            draw.text((282, 67), f"{int(progress.fraction * 100)}%", font=SMALL, fill=t.accent)
            draw.rounded_rectangle((7, 80, 312, 86), radius=3, fill=t.panel, outline=t.border)
            fill_width = round(303 * progress.fraction)
            if fill_width:
                draw.rounded_rectangle((8, 81, 8 + fill_width, 85), radius=2, fill=t.accent)
        else:
            draw.text((8, 70), "No measured phase progress from upstream", font=SMALL, fill=t.muted)
            draw.line((7, 84, 312, 84), fill=t.border)

        draw.rounded_rectangle((6, 91, 314, 149), radius=4, fill=t.panel, outline=t.border)
        keys = snapshot.keys
        count = len(keys)
        draw.text((12, 94), f"Reported keys  {count}", font=SMALL, fill=t.accent)
        start = min(count - 1, self.key_row) // 2 * 2 if count else 0
        if count:
            visible = keys[start:start + 2]
            draw.text((255, 94), f"{start + 1}-{start + len(visible)}/{count}", font=SMALL, fill=t.muted)
            for index, key in enumerate(visible):
                y = 106 + index * 21
                selected = start + index == self.key_row
                if selected:
                    draw.rounded_rectangle((9, y - 1, 311, y + 20), radius=3, fill=t.selected)
                label = f"Sector {key.sector:03d} · {key.key_type}" if key.sector is not None else "Key · sector unknown"
                draw.text((13, y), _fit(draw, label, 179, SMALL), font=SMALL, fill=t.text)
                draw.text((203, y), _fit(draw, key.source, 104, SMALL), font=SMALL, fill=t.muted)
                draw.text((13, y + 9), key.value, font=FONT, fill=t.accent)
        else:
            draw.text((13, 113), "Waiting for upstream key output", font=FONT, fill=t.muted)
            draw.text((13, 131), "Esc shows every raw line", font=SMALL, fill=t.muted)
        self._footer(draw, "S save  Esc raw  Up/Dn key  Left/Right page")

    def _title(self, draw, title: str) -> None:
        draw.text((8, 29), _fit(draw, title, 304, TITLE), font=TITLE, fill=self.theme.text)

    def _footer(self, draw, text: str) -> None:
        draw.rectangle((0, 152, WIDTH, HEIGHT), fill=self.theme.panel)
        draw.text((8, 155), _fit(draw, text, 304, SMALL), font=SMALL, fill=self.theme.muted)

    def _list(self, draw, items, selected: int, *, top: int, row_height: int, visible: int,
              page_aligned: bool = False) -> None:
        if not items:
            return
        selected = min(selected, len(items) - 1)
        start = ((selected // visible) * visible if page_aligned else
                 max(0, min(selected - visible + 1, len(items) - visible)))
        for row, index in enumerate(range(start, min(start + visible, len(items)))):
            y = top + row * row_height
            if index == selected:
                draw.rounded_rectangle((5, y - 1, 315, y + row_height - 2), radius=3, fill=self.theme.selected)
            draw.text((10, y + 2), _fit(draw, str(items[index]), 296, FONT), font=FONT,
                      fill=self.theme.text if index == selected else self.theme.muted)
        if len(items) > visible:
            height = visible * row_height - 2
            thumb = max(4, round(height * visible / len(items)))
            offset = round((height - thumb) * min(start, len(items) - visible) / (len(items) - visible))
            draw.rectangle((317, top, 319, top + height), fill=self.theme.panel)
            draw.rectangle((317, top + offset, 319, top + offset + thumb), fill=self.theme.muted)

    def _text_lines(self, draw, lines, *, top: int, visible: int) -> None:
        self.scroll = min(self.scroll, max(0, len(lines) - visible))
        for index, line in enumerate(lines[self.scroll:self.scroll + visible]):
            draw.text((8, top + 13 * index), line, font=SMALL, fill=self.theme.text)
