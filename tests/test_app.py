"""Host checks for PM0 navigation, themes, and staged updates."""

from pathlib import Path
import os
import stat
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import ImageDraw

from pm0.app import App, FLASH_CHOICES, HEIGHT, MENU, WIDTH, load_endpoints
from pm0.backend import BluetoothDevice, Connection
from pm0.bwm_wifi import WifiJoinResult
from pm0.catalog import Catalog, CommandEntry
from pm0.connections import BluetoothLink, PairingResult
from pm0.flash import FlashEvent
from pm0.keys import Key
from pm0.terminal import TerminalEvent, TerminalScreen
from pm0.theme import THEMES, load_theme
from pm0.workflows import WORKFLOWS

PM5_USB = "/dev/serial/by-id/usb-proxmark5_test-if00"


class AppTests(unittest.TestCase):
    def _open_bwm_wifi_guide(self):
        self.app.active = Connection("Proxmark 5", PM5_USB, "usb")
        self.app.client = Path("/test/client/proxmark3")
        self.app.selected_workflow = next(item for item in WORKFLOWS
                                          if item.key == "bwm_wifi_join")
        self.app.screen = "workflow_detail"
        with patch.object(self.app, "_guide_available", return_value=True):
            self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_bwm_wifi_ssid")

    def _fill_bwm_wifi_guide(self, secret="testpass123"):
        self._open_bwm_wifi_guide()
        self.app.entry = "My Home"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_bwm_wifi_password")
        self.app.entry = secret

    def test_bwm_wifi_guide_requires_direct_selected_link(self):
        workflow = next(item for item in WORKFLOWS if item.key == "bwm_wifi_join")
        self.app.selected_workflow = workflow
        self.app.screen = "workflow_detail"
        self.app.active = None
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "output")
        self.assertIn("Choose a PM5 USB", self.app.output_text)
        self.app.active = Connection("Bridge", "tcp:127.0.0.1:18888", "bridge")
        self.app.screen = "workflow_detail"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "output")
        self.assertIn("stable", self.app.output_title.lower())
        self.app.active = Connection("Unstable USB", "/dev/ttyACM0", "usb")
        self.app.screen = "workflow_detail"
        self.app.handle(Key("ENTER"))
        self.assertIn("/dev/serial/by-id", self.app.output_text)

    def test_bwm_wifi_password_is_masked_and_cleared_on_cancel(self):
        secret = "testpass123"
        self._fill_bwm_wifi_guide(secret)
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
            self.app.render()
        visible = " ".join(call.args[2] for call in draw_text.call_args_list
                           if isinstance(call.args[2], str))
        self.assertNotIn(secret, visible)
        self.assertIn("*" * len(secret), visible)
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "workflow_detail")
        self.assertEqual(self.app.entry, "")
        self.assertEqual(self.app.bwm_wifi_ssid, "")
        self.assertIsNone(self.app._bwm_wifi_password)

    def test_bwm_wifi_confirmation_and_dispatch_never_use_console_log_paths(self):
        secret = "testpass123"
        self._fill_bwm_wifi_guide(secret)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "bwm_wifi_confirm")
        self.assertNotIn(secret, self.app.output_text)
        self.assertNotIn(secret, repr(self.app.output_lines))
        self.assertEqual(self.app.entry, "")
        with patch.object(self.app, "_run_command") as normal_command, \
             patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        normal_command.assert_not_called()
        self.assertEqual(task.call_args.args[0], "bwm_wifi_join")
        self.assertIsNone(self.app._bwm_wifi_password)
        self.assertEqual(self.app.bwm_wifi_ssid, "")
        self.assertNotIn(secret, self.app.output_text)
        self.assertNotIn(secret, repr(self.app.tag_notebook.records))
        self.assertNotIn(secret, self.app._terminal_pending_echo)
        action = task.call_args.args[1]
        evidence = SimpleNamespace(model="pm5", port=PM5_USB,
                                   usb_serial="PM5-123", usb_generation="1-2:7")
        with patch("pm0.flash.probe_device", return_value=evidence) as probe, \
             patch("pm0.app.probe_usb_identity", return_value=SimpleNamespace(serial="PM5-123")), \
             patch("pm0.flash.usb_enumeration_generation", return_value="1-2:7"), \
             patch("pm0.app.run_bwm_wifi_join", return_value=WifiJoinResult(True, "tcp:192.168.1.77:18888", "BWM Wi-Fi connected")) as join:
            result = action()
        probe.assert_called_once()
        join.assert_called_once()
        self.assertEqual(result.endpoint, "tcp:192.168.1.77:18888")

    def test_bwm_wifi_rejects_other_device_before_private_command(self):
        self._fill_bwm_wifi_guide()
        self.app.handle(Key("ENTER"))
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        with patch("pm0.flash.probe_device", return_value=SimpleNamespace(model="rdv4", port=PM5_USB)), \
             patch("pm0.app.run_bwm_wifi_join") as join:
            result = task.call_args.args[1]()
        join.assert_not_called()
        self.assertFalse(result.joined)

    def test_bwm_wifi_rejects_usb_identity_change_before_password(self):
        self._fill_bwm_wifi_guide()
        self.app.handle(Key("ENTER"))
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        evidence = SimpleNamespace(model="pm5", port=PM5_USB,
                                   usb_serial="PM5-123", usb_generation="1-2:7")
        with patch("pm0.flash.probe_device", return_value=evidence), \
             patch("pm0.app.probe_usb_identity", return_value=SimpleNamespace(serial="OTHER")), \
             patch("pm0.flash.usb_enumeration_generation", return_value="1-2:8"), \
             patch("pm0.app.run_bwm_wifi_join") as join:
            result = task.call_args.args[1]()
        join.assert_not_called()
        self.assertFalse(result.joined)
        self.assertNotIn("testpass123", repr(result))

    def test_bwm_wifi_close_cancels_pending_private_client(self):
        self._fill_bwm_wifi_guide()
        self.app.handle(Key("ENTER"))
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        guard = self.app._bwm_wifi_guard
        self.assertIsNotNone(guard)
        self.app.close()
        self.assertTrue(guard.cancelled)
        self.assertIsNone(self.app._bwm_wifi_guard)
        with patch("pm0.flash.probe_device") as probe, \
             patch("pm0.app.run_bwm_wifi_join") as join:
            result = task.call_args.args[1]()
        probe.assert_not_called()
        join.assert_not_called()
        self.assertFalse(result.joined)

    def test_bwm_wifi_errors_are_fixed_and_endpoint_saves_only_after_success(self):
        secret = "testpass123"
        self._fill_bwm_wifi_guide(secret)
        self.app.handle(Key("ENTER"))
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        with patch("pm0.flash.probe_device", side_effect=RuntimeError("echo --pwd " + secret)):
            result = task.call_args.args[1]()
        self.assertNotIn(secret, repr(result))
        self.app.results.put(("bwm_wifi_join", result, None))
        self.app.tick()
        self.assertNotIn(secret, self.app.output_text)
        self.assertIsNone(self.app.bwm_wifi_endpoint)
        self.app.handle(Key("A", "a"))
        self.assertNotIn("tcp:192.168.1.77:18888", self.app.endpoints)
        self.app.results.put(("bwm_wifi_join", None, "echo --pwd " + secret))
        self.app.tick()
        self.assertNotIn(secret, self.app.output_text)
        self.app.results.put(("bwm_wifi_join", WifiJoinResult(True, "tcp:192.168.1.77:18888", "ok"), None))
        self.app.tick()
        self.assertEqual(self.app.screen, "bwm_wifi_result")
        self.app.handle(Key("A", "a"))
        self.assertIn("tcp:192.168.1.77:18888", self.app.endpoints)

    def test_catalog_search_keeps_every_matching_command_selectable(self):
        self.app.catalog = Catalog(tuple(
            CommandEntry(f"hf test {index:04d}", "Test", "usage: hf test")
            for index in range(600)
        ))
        self.app.catalog_query = "hf"
        self.app._apply_catalog_query()
        self.assertEqual(len(self.app.catalog_entries), 600)
        self.app.screen = "catalog"
        self.app.row_index = 599
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.selected_command.path, "hf test 0599")

    def test_catalog_command_editor_accepts_long_upstream_input(self):
        self.app.screen = "entry_command"
        self.app.entry_kind = "command"
        self.app.entry = "x" * 4096
        self.app.handle(Key("A", "a"))
        self.assertEqual(len(self.app.entry), 4097)

    def test_catalog_detail_shows_upstream_offline_availability(self):
        self.app.screen = "catalog_detail"
        for offline, expected in ((True, "Available offline"),
                                  (False, "Needs Proxmark connection"),
                                  (None, "Offline use unverified")):
            with self.subTest(offline=offline):
                self.app.selected_command = CommandEntry(
                    "hf test", "Test command", "usage: hf test",
                    available_offline=offline,
                )
                with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
                    self.app.render()
                visible_text = [call.args[2] for call in draw_text.call_args_list
                                if isinstance(call.args[2], str)]
                self.assertIn(expected, visible_text)

    def test_catalog_library_helper_shows_help_without_run_action(self):
        self.app.screen = "catalog_detail"
        self.app.selected_command = CommandEntry(
            "amiibo/__init__.py", "Bundled library",
            "Library only: imported by other scripts; no direct run action.",
            kind="script",
        )
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
            self.app.render()
        visible_text = [call.args[2] for call in draw_text.call_args_list
                        if isinstance(call.args[2], str)]
        self.assertTrue(any("Library only" in line for line in visible_text))
        with patch.object(self.app, "_run_command") as run_command:
            self.app.handle(Key("ENTER"))
        run_command.assert_not_called()
        self.assertEqual(self.app.screen, "catalog_detail")
        self.assertIsNone(self.app.terminal)

    def test_catalog_bwm_wifi_command_opens_masked_guide(self):
        self.app.active = Connection("Proxmark 5", PM5_USB, "usb")
        self.app.client = Path("/test/client/proxmark3")
        self.app.selected_command = CommandEntry(
            "pm5 bwm wifi on", "Set BWM Wi-Fi", "usage: pm5 bwm wifi on"
        )
        self.app.screen = "catalog_detail"
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
            self.app.render()
        visible_text = [call.args[2] for call in draw_text.call_args_list
                        if isinstance(call.args[2], str)]
        self.assertTrue(any("Enter masked setup" in line for line in visible_text))
        with patch.object(self.app, "_guide_available", return_value=True), \
             patch.object(self.app, "_run_command") as run_command:
            self.app.handle(Key("ENTER"))
        run_command.assert_not_called()
        self.assertEqual(self.app.selected_workflow.key, "bwm_wifi_join")
        self.assertEqual(self.app.screen, "entry_bwm_wifi_ssid")
        self.assertIsNone(self.app.terminal)

    def test_catalog_pages_through_all_entries_and_keeps_selection(self):
        self.app.catalog_entries = [
            CommandEntry(f"hf test {index:04d}", "Test", "usage: hf test")
            for index in range(13)
        ]
        self.app.screen = "catalog"
        self.app.handle(Key("PAGEDOWN"))
        self.assertEqual(self.app.row_index, 5)
        self.app.handle(Key("PAGEDOWN"))
        self.assertEqual(self.app.row_index, 10)
        self.app.handle(Key("PAGEDOWN"))
        self.assertEqual(self.app.row_index, 12)
        self.app.handle(Key("PAGEUP"))
        self.assertEqual(self.app.row_index, 7)
        self.app.handle(Key("LEFT"))
        self.assertEqual(self.app.row_index, 2)
        self.app.handle(Key("LEFT"))
        self.assertEqual(self.app.row_index, 0)
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.row_index, 5)
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.row_index, 10)
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.row_index, 12)
        self.app.handle(Key("LEFT"))
        self.assertEqual(self.app.row_index, 7)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.selected_command.path, "hf test 0007")

    def test_catalog_left_right_displays_whole_new_pages(self):
        self.app.catalog_entries = [
            CommandEntry(f"hf test {index:04d}", "Test", "usage: hf test")
            for index in range(13)
        ]
        self.app.screen = "catalog"

        def visible_commands():
            with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw_text:
                self.app.render()
            return [call.args[2] for call in draw_text.call_args_list
                    if isinstance(call.args[2], str) and call.args[2].startswith("hf test ")]

        self.assertEqual(visible_commands(), [f"hf test {i:04d}" for i in range(5)])
        self.app.handle(Key("RIGHT"))
        self.assertEqual(visible_commands(), [f"hf test {i:04d}" for i in range(5, 10)])
        self.app.handle(Key("RIGHT"))
        self.assertEqual(visible_commands(), [f"hf test {i:04d}" for i in range(10, 13)])
        self.app.handle(Key("LEFT"))
        self.assertEqual(visible_commands(), [f"hf test {i:04d}" for i in range(5, 10)])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config = self.root / "connections.json"
        self.theme_file = self.root / "settings.json"
        self.app = App(
            discover=lambda: [Connection("Proxmark USB", "/dev/ttyACM0", "usb")],
            client=False,
            config=self.config,
            theme_file=self.theme_file,
            workspace=self.root / "workspace",
            bundle_dirs=(self.root / "workspace" / "updates", self.root / "downloads"),
        )
        self.addCleanup(self.app.close)

    def test_all_primary_screens_render_at_native_resolution(self):
        for screen in ("home", "devices", "catalog", "console", "key_activity", "key_workflows", "quick", "flash",
                       "updates", "bundle_picker", "files", "themes", "output"):
            self.app.screen = screen
            self.assertEqual(self.app.render().size, (WIDTH, HEIGHT), screen)

    def test_connections_c_shortcut_wins_over_letter_arrow_but_fn_right_pages(self):
        self.app.screen = "devices"
        with patch.object(self.app, "_auto_bluetooth") as connect:
            self.app.handle(Key("C", "c"))
            connect.assert_called_once_with()
            self.app.handle(Key("RIGHT"))
            self.assertEqual(connect.call_count, 1)
        self.assertEqual(self.app.row_index, 5)
        self.app.handle(Key("HOME"))
        self.app.handle(Key("X", "x"))
        self.assertEqual(self.app.row_index, 1)

    def test_help_preserves_selection_and_scroll_without_dispatching_actions(self):
        self.app.screen = "catalog"
        self.app.row_index, self.app.scroll = 23, 4
        self.app.catalog_query = "hardware"
        with patch.object(self.app, "_task") as task, patch.object(self.app, "_run_command") as command:
            self.app.handle(Key("?", "?"))
            self.assertIn("All commands", "\n".join(self.app.controls_lines))
            self.app.handle(Key("RIGHT"))
            self.assertEqual(self.app.controls_scroll, 8)
            self.app.handle(Key("END"))
            self.assertEqual(self.app.controls_scroll, len(self.app.controls_lines) - 8)
            self.app.handle(Key("HOME"))
            self.assertEqual(self.app.controls_scroll, 0)
            for theme in THEMES:
                self.app.theme = theme
                self.assertEqual(self.app.render().size, (WIDTH, HEIGHT))
            self.app.handle(Key("ESC"))
            task.assert_not_called()
            command.assert_not_called()
        self.assertIsNone(self.app.controls_lines)
        self.assertEqual((self.app.screen, self.app.row_index, self.app.scroll, self.app.catalog_query),
                         ("catalog", 23, 4, "hardware"))

    def test_help_menu_and_question_mark_leave_console_and_text_input_intact(self):
        self.app.menu_index = MENU.index("Help & controls")
        self.app.handle(Key("ENTER"))
        self.assertIn("Console", self.app.controls_lines)
        self.app.handle(Key("ENTER"))
        self.assertIsNone(self.app.controls_lines)
        self.app.screen, self.app.entry_kind, self.app.entry = "entry_search", "search", ""
        self.app.handle(Key("?", "?"))
        self.assertEqual(self.app.entry, "?")
        self.assertIsNone(self.app.controls_lines)
        self.app.screen = "console"
        self.app.terminal = Mock(alive=True)
        self.app.handle(Key("?", "?"))
        self.app.terminal.send.assert_called_once_with("?")
        self.assertIsNone(self.app.controls_lines)

    def test_main_lists_page_and_bound_first_last_selection(self):
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.menu_index, 6)
        self.app.handle(Key("END"))
        self.assertEqual(self.app.menu_index, len(MENU) - 1)
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.menu_index, len(MENU) - 1)
        self.app.handle(Key("HOME"))
        self.assertEqual(self.app.menu_index, 0)
        self.app.workspace.mkdir(parents=True, exist_ok=True)
        for index in range(13):
            (self.app.workspace / f"sample-{index:02d}.txt").write_text("saved output")
        self.app.bundle_entries = [self.root / f"bundle-{index}.tar.gz" for index in range(13)]
        self.app.bluetooth_candidates = [BluetoothDevice(f"00:11:22:33:44:{index:02X}", "BlueShark", "bt", True)
                                         for index in range(13)]
        for screen in ("files", "bundle_picker", "bluetooth_choose"):
            with self.subTest(screen=screen):
                self.app.screen, self.app.row_index = screen, 0
                self.app.handle(Key("PAGEDOWN"))
                self.assertEqual(self.app.row_index, 5)
                self.app.handle(Key("END"))
                self.assertEqual(self.app.row_index, 12)
                self.app.handle(Key("RIGHT"))
                self.assertEqual(self.app.row_index, 12)
                self.app.handle(Key("HOME"))
                self.assertEqual(self.app.row_index, 0)

    def test_empty_bluetooth_chooser_and_bundle_list_page_without_selecting(self):
        for screen in ("bluetooth_choose", "bundle_picker"):
            self.app.screen, self.app.row_index = screen, 2
            for name in ("END", "UP", "DOWN", "ENTER"):
                self.app.handle(Key(name))
            self.assertEqual(self.app.row_index, 0)

    def test_connections_paging_displays_the_next_whole_page(self):
        self.app.connections = [Connection(f"USB candidate {index:02d}", f"/dev/ttyACM{index}", "usb")
                                for index in range(13)]
        self.app.screen, self.app.row_index = "devices", 0
        self.app.handle(Key("RIGHT"))
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw:
            self.app.render()
        labels = [call.args[2] for call in draw.call_args_list
                  if isinstance(call.args[2], str) and call.args[2].startswith("USB candidate")]
        self.assertEqual(labels, [f"USB candidate {index:02d}" for index in range(5, 10)])

    def test_cancelled_bluetooth_scan_cannot_start_pairing_or_save_a_result(self):
        self.app.client = Path("/client")
        with patch.object(self.app, "_task"):
            self.app._auto_bluetooth()
        self.app.busy = True
        self.app.handle(Key("ESC"))
        self.assertTrue(self.app._bluetooth_cancel.is_set())
        self.assertTrue(self.app.busy)
        self.assertEqual(self.app.output_title, "Cancelling Bluetooth")
        self.app.results.put(("bluetooth_auto_scan", [BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", False)], None))
        with patch.object(self.app, "_connect_bluetooth") as connect:
            self.assertTrue(self.app.tick(), "Cancellation completion must redraw the display")
        connect.assert_not_called()
        self.assertFalse(self.app.busy)
        self.assertEqual(self.app.output_title, "Bluetooth cancelled")
        self.assertEqual(load_endpoints(self.config), [])
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "devices")

    def test_system_check_runs_background_local_diagnostics_and_renders_report(self):
        collect, formatter = Mock(return_value={"ok": True}), Mock(return_value="Local checks passed")
        diagnostics = SimpleNamespace(collect_diagnostics=collect, format_diagnostics=formatter)
        self.app.menu_index = MENU.index("System check")
        with patch.dict("sys.modules", {"pm0.diagnostics": diagnostics}), patch.object(self.app, "_task") as task, \
                patch.object(self.app, "_run_command") as run:
            self.app.handle(Key("ENTER"))
            self.assertEqual(task.call_args.args, ("diagnostics", collect))
            self.app.results.put(("diagnostics", {"ok": True}, None))
            self.app.tick()
            run.assert_not_called()
        formatter.assert_called_once_with({"ok": True})
        self.assertEqual((self.app.output_title, self.app.output_text), ("System check", "Local checks passed"))

    def test_startup_warns_when_detached_flash_is_still_running(self):
        active = self.root / "flash-state" / "job-1"
        with patch("pm0.flash_process.active_flash_workers", return_value=(active,)):
            recovered = App(
                discover=lambda: [], client=False, config=self.config,
                theme_file=self.theme_file, workspace=self.root / "recovery-workspace",
                bundle_dirs=(self.root / "recovery-workspace" / "updates",),
            )
        self.addCleanup(recovered.close)
        self.assertEqual(recovered.output_title, "Flash still running")
        self.assertIn(str(active / "events.jsonl"), recovered.output_text)
        self.assertIn("Keep the Proxmark and Cardputer powered", recovered.output_text)

    def test_saved_endpoint_add_and_remove(self):
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "devices")
        self.app.row_index = self.app._device_options().index("Add endpoint")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_endpoint")
        self.app.entry = "tcp:192.168.1.50"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.active.port, "tcp:192.168.1.50:18888")
        self.assertEqual(load_endpoints(self.config), ["tcp:192.168.1.50:18888"])
        self.app.handle(Key("ENTER"))
        self.app.row_index = 1
        self.app.handle(Key("D", "d"))
        self.assertEqual(load_endpoints(self.config), [])

    def test_usb_requires_explicit_selection_and_offline_can_be_reselected(self):
        self.assertIsNone(self.app.active)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "devices")
        self.app.row_index = 0
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.active.port, "/dev/ttyACM0")

        self.app.screen = "devices"
        self.app.row_index = self.app._device_options().index("Use offline console")
        self.app.handle(Key("ENTER"))
        self.assertIsNone(self.app.active)
        self.assertEqual(self.app.screen, "home")
        self.app.refresh()
        self.assertIsNone(self.app.active)

    def test_live_bridge_endpoint_is_transient(self):
        endpoint = Connection("Local BWM bridge", "tcp:127.0.0.1:18889", "bridge")
        self.app.bridge = SimpleNamespace(alive=True, connection=endpoint, stop=lambda: None)
        self.app.refresh()
        self.assertIn(endpoint, self.app.connections)
        self.assertEqual(load_endpoints(self.config), [])
        self.app.bridge.alive = False
        self.app.refresh()
        self.assertNotIn(endpoint, self.app.connections)

    def test_invalid_endpoint_explains_error(self):
        self.app.handle(Key("ENTER"))
        self.app.row_index = self.app._device_options().index("Add endpoint")
        self.app.handle(Key("ENTER"))
        self.app.entry = "ssh:host"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Invalid endpoint")

    def test_blueshark_pin_keeps_selected_address(self):
        self.app.scanned = [BluetoothDevice("AA:BB:CC:DD:EE:FF", "BlueShark", "bt", False)]
        self.app.refresh()
        self.app.screen = "devices"
        self.app.row_index = 1
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_pin")
        self.assertEqual(self.app.pending_pair_address, "AA:BB:CC:DD:EE:FF")

    def test_connections_focuses_automatic_bluetooth_setup(self):
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app._device_options()[self.app.row_index], "Connect Bluetooth")
        self.app.client = Path("/client")
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        self.assertEqual(task.call_args.args[0], "bluetooth_auto_scan")

    def test_one_fresh_product_connects_without_another_selection(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "PM3_RDV4.0", "bt", False)
        self.app.results.put(("bluetooth_auto_scan", [device], None))
        with patch.object(self.app, "_connect_bluetooth") as connect:
            self.app.tick()
        connect.assert_called_once_with(device)
        self.assertEqual(load_endpoints(self.config), [])

    def test_multiple_nearby_proxmarks_require_a_selection(self):
        first = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", False)
        second = BluetoothDevice("AA:BB:CC:DD:EE:FF", "PM5 BWM", "ble", False)
        self.app.results.put(("bluetooth_auto_scan", [first, second], None))
        with patch.object(self.app, "_connect_bluetooth") as connect:
            self.app.tick()
            connect.assert_not_called()
            self.assertEqual(self.app.screen, "bluetooth_choose")
            self.app.handle(Key("DOWN"))
            self.app.handle(Key("ENTER"))
        connect.assert_called_once_with(second)
        self.assertEqual(self.app.render().size, (WIDTH, HEIGHT))

    def test_no_bluetooth_product_is_a_helpful_non_connection(self):
        self.app.results.put(("bluetooth_auto_scan", [], None))
        self.app.tick()
        self.assertEqual(self.app.output_title, "No Proxmark found")
        self.assertEqual(load_endpoints(self.config), [])

    def test_only_verified_bluetooth_result_is_saved_and_selected(self):
        link = BluetoothLink(Connection("BlueShark · RDV4", "bt:01:23:45:67:89:AB", "bt"), "rdv4", "device.... PM3 RDV4")
        self.app.results.put(("bluetooth_connect", link, None))
        self.app.tick()
        self.assertEqual(self.app.active, link.connection)
        self.assertEqual(load_endpoints(self.config), [link.connection.port])
        self.assertEqual(load_endpoints(self.app.verified_bluetooth_path), [link.connection.port])
        self.assertEqual(self.app.output_title, "Bluetooth connected")

    def test_quick_reconnect_uses_verified_result_and_opens_console_on_enter(self):
        link = BluetoothLink(Connection("BlueShark · RDV4", "bt:01:23:45:67:89:AB", "bt"), "rdv4", "")
        self.app.results.put(("bluetooth_auto_scan", link, None))
        self.app.tick()
        self.assertEqual(self.app.active, link.connection)
        self.assertEqual(load_endpoints(self.app.verified_bluetooth_path), [link.connection.port])
        self.assertEqual(self.app.screen, "bluetooth_connected")
        self.assertEqual(self.app.render().size, (WIDTH, HEIGHT))
        with patch.object(self.app, "_ensure_terminal", return_value=True) as terminal:
            self.app.handle(Key("ENTER"))
        terminal.assert_called_once_with()
        self.assertEqual(self.app.screen, "console")

    def test_cancelled_quick_reconnect_discards_late_success(self):
        link = BluetoothLink(Connection("PM5 BWM", "ble:01:23:45:67:89:AB", "ble"), "pm5", "")
        self.app.bluetooth_setup_running = self.app.busy = True
        self.app._bluetooth_cancel.set()
        self.app.results.put(("bluetooth_auto_scan", link, None))
        self.app.tick()
        self.assertIsNone(self.app.active)
        self.assertEqual(load_endpoints(self.app.verified_bluetooth_path), [])
        self.assertFalse(self.app.busy)

    def test_bluetooth_failure_has_direct_retry_and_rescan_actions(self):
        device = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", False)
        self.app.bluetooth_target = device
        self.app.screen = "bluetooth_retry"
        with patch.object(self.app, "_connect_bluetooth") as connect:
            self.app.handle(Key("TEXT", "r"))
        connect.assert_called_once_with(device)
        with patch.object(self.app, "_auto_bluetooth") as scan:
            self.app.handle(Key("TEXT", "s"))
        scan.assert_called_once_with()

    def test_failed_connection_offers_code_retry_without_saving_endpoint(self):
        self.app.bluetooth_target = BluetoothDevice("01:23:45:67:89:AB", "BlueShark", "bt", False)
        self.app.results.put(("bluetooth_connect", None, "Pairing failed"))
        self.app.tick()
        self.assertIsNone(self.app.active)
        self.assertEqual(load_endpoints(self.config), [])
        self.assertEqual(self.app.screen, "bluetooth_retry")
        self.app.handle(Key("ENTER"))
        self.app.entry = "482913"
        with patch.object(ImageDraw.ImageDraw, "text", autospec=True) as draw:
            self.app.render()
        self.assertNotIn("482913", " ".join(str(call.args[2]) for call in draw.call_args_list))
        with patch.object(self.app, "_connect_bluetooth") as connect:
            self.app.handle(Key("ENTER"))
        self.assertEqual(connect.call_args.args[1], "482913")
        self.assertEqual(self.app.entry, "")

    def test_progress_keeps_worker_busy_and_close_discards_late_success(self):
        self.app.busy = True
        self.app.results.put(("bluetooth_progress", "Pairing…", None))
        self.app.tick()
        self.assertTrue(self.app.busy)
        self.app.close()
        link = BluetoothLink(Connection("BlueShark", "bt:01:23:45:67:89:AB", "bt"), "rdv4", "")
        self.app.results.put(("bluetooth_connect", link, None))
        self.app.tick()
        self.assertEqual(load_endpoints(self.config), [])
        self.assertIsNone(self.app.active)

    def test_renamed_scan_result_requires_explicit_bt_or_ble_selection(self):
        self.app.client = Path("/client")
        address = "01:23:45:67:89:AB"
        self.app.scanned = [BluetoothDevice(address, "MyCustomWirelessModuleName", "unknown", False)]
        self.app.refresh()
        self.assertEqual([(item.label, item.port) for item in self.app.connections[1:]], [
            ("BT Classic: MyCustomWirelessModuleName", f"bt:{address}"),
            ("BLE: MyCustomWirelessModuleName", f"ble:{address}"),
        ])
        self.app.screen = "devices"
        self.app.row_index = 2
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        self.assertEqual(task.call_args.args[0], "bluetooth_connect")
        self.assertEqual(self.app.bluetooth_target.transport_hint, "ble")
        self.assertIsNone(self.app.active)
        self.assertEqual(load_endpoints(self.config), [])

    def test_renamed_classic_choice_shows_pin_before_pairing(self):
        address = "AA:BB:CC:DD:EE:FF"
        self.app.scanned = [BluetoothDevice(address, "RenamedModule", "unknown", False)]
        self.app.refresh()
        self.app.screen = "devices"
        self.app.row_index = 1
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        task.assert_not_called()
        self.assertEqual(self.app.screen, "entry_pin")
        self.assertEqual(self.app.pending_pair_address, address)

    def test_bwm_pairing_can_be_started_from_a_scanned_or_saved_ble_endpoint(self):
        self.app.client = Path("/client")
        self.app.scanned = [BluetoothDevice("01:23:45:67:89:AB", "Proxmark5 BWM", "ble", False)]
        self.app.refresh()
        self.app.screen = "devices"
        self.app.row_index = 1
        self.app.handle(Key("P", "p"))
        self.assertEqual(self.app.screen, "entry_pin")
        self.assertEqual(self.app.entry_kind, "bwm_passkey")
        self.assertEqual(self.app.pending_pair_address, "01:23:45:67:89:AB")
        self.assertEqual(self.app.entry, "123456")
        self.app.entry = "482913"
        with patch.object(self.app, "_task") as task, patch("pm0.app.pair_bwm") as pair:
            self.app.handle(Key("ENTER"))
            self.assertEqual(task.call_args.args[0], "pair_bwm")
            task.call_args.args[1]()
            pair.assert_called_once_with("01:23:45:67:89:AB", "482913")

        self.app.results.put(("pair_bwm", PairingResult("01:23:45:67:89:AB", True, True,
                                                        "Paired and trusted"), None))
        with patch.object(self.app, "_task") as task:
            self.app.tick()
        self.assertEqual(task.call_args.args[0], "bluetooth_connect")
        self.assertIsNone(self.app.active)
        self.assertEqual(load_endpoints(self.config), [])
        link = BluetoothLink(Connection("PM5 BWM", "ble:01:23:45:67:89:AB", "ble"), "pm5", "")
        self.app.results.put(("bluetooth_connect", link, None))
        self.app.tick()
        self.assertEqual(self.app.active.port, "ble:01:23:45:67:89:AB")
        self.assertEqual(load_endpoints(self.config), ["ble:01:23:45:67:89:AB"])
        self.app.screen = "devices"
        self.app.row_index = 1
        self.app.handle(Key("P", "p"))
        self.assertEqual(self.app.entry_kind, "bwm_passkey")

    def test_five_themes_persist_and_default_green(self):
        self.assertGreaterEqual(len(THEMES), 5)
        self.assertEqual(self.app.theme.key, "terminal-green")
        self.app.screen = "themes"
        self.app.row_index = 3
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.theme.key, THEMES[3].key)
        self.assertEqual(load_theme(self.theme_file).key, THEMES[3].key)

    def test_console_runs_offline_commands_without_selected_device(self):
        self.app.active = None
        self.app.client = self.root / "proxmark3"
        with patch("pm0.graphics.GraphicsServer") as graphics, \
                patch("pm0.terminal.TerminalSession.for_client") as create:
            graphics.return_value.start.return_value.path = self.root / "bridge.sock"
            create.return_value.alive = True
            self.app._run_command("help")
            self.assertEqual(create.call_args.args[:2], (self.app.client, None))
            self.assertEqual(create.call_count, 1)
            create.return_value.send_line.assert_called_once_with("help")
            self.assertEqual(self.app.screen, "console")

    def test_catalog_key_command_opens_live_view_with_raw_console_one_action_away(self):
        self.app.client = self.root / "proxmark3"
        self.app.terminal = Mock(alive=True)
        self.app.terminal_port = None
        self.app.terminal_screen = TerminalScreen(cols=50, rows=8)
        self.app.screen = "entry_command"
        self.app.entry_kind = "command"
        self.app.entry = "hf mf autopwn --1k"
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_once_with("hf mf autopwn --1k")
        self.assertEqual(self.app.screen, "key_activity")

        output = ("[=] --- Enter dictionary recovery mode -----\r\n"
                  "[+] 000 | 003 | A0A1A2A3A4A5 | D | ------------ | 0\r\n"
                  "[+] 001 | 007 | FFFFFFFFFFFF | U | ------------ | P\r\n"
                  "[+] 002 | 011 | 112233445566 | N | ------------ | 0\r\n")
        self.app.terminal.poll.return_value = [TerminalEvent("output", output)]
        self.app.tick()
        snapshot = self.app.key_activity.snapshot()
        self.assertEqual(snapshot.phase, "Dictionary recovery")
        self.assertEqual([item.value for item in snapshot.keys],
                         ["A0A1A2A3A4A5", "FFFFFFFFFFFF", "112233445566"])
        self.assertEqual([item.source for item in snapshot.keys], ["dictionary", "user", "nested"])
        frame = self.app.render()
        self.assertEqual(frame.size, (WIDTH, HEIGHT))
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.key_row, 2)
        self.assertNotEqual(self.app.render().tobytes(), frame.tobytes())
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "console")
        self.assertIn("A0A1A2A3A4A5", "\n".join(self.app.terminal_screen.all_lines()))
        self.app.terminal.close.assert_not_called()
        self.app.terminal.poll.return_value = [TerminalEvent(
            "output", "[+] 003 | 013 | 010203040506 | D | ------------ | 0\r\n")]
        self.app.tick()
        self.assertEqual(len(self.app.key_activity.snapshot().keys), 3)

    def test_key_view_shows_full_plus_key_and_only_measured_phase_progress(self):
        self.app.key_activity.reset("hf mfp chk -s 0 -e 6")
        self.app.screen = "key_activity"
        self.assertIsNone(self.app.key_activity.snapshot().progress)
        before = self.app.render()
        value = "00112233445566778899AABBCCDDEEFF"
        self.app.key_activity.feed(f"[=] Found key for sector 0 key A [ {value} ]\r\n")
        after = self.app.render()
        self.assertNotEqual(after.tobytes(), before.tobytes())
        self.assertEqual(self.app.key_activity.snapshot().keys[0].value, value)

        self.app.key_activity.reset("hf mf fchk --1k")
        self.app.key_activity.feed("[=] Running strategy 1\n[\\] Testing 25/100 (25.0 % )")
        self.assertEqual(self.app.key_activity.snapshot().progress.done, 25)
        progress_frame = self.app.render()
        self.assertEqual(progress_frame.getpixel((20, 82)),
                         tuple(bytes.fromhex(self.app.theme.accent[1:])))

    def test_classic_chk_workflow_shows_measured_progress_and_reported_keys(self):
        self.app.menu_index = MENU.index("Key activity")
        self.app.handle(Key("ENTER"))
        self.app.row_index = next(index for index, item in enumerate(self.app._key_workflow_options())
                                  if item[1] == "hf mf chk")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.entry, "hf mf chk")
        self.app.key_activity.reset(self.app.entry)
        self.app.screen = "key_activity"
        before = self.app.render()
        self.app.key_activity.feed("[=] Running strategy 1\n\r[\\] Testing 25/100 (25.0 % )")
        self.app.key_activity.feed("\r[+] 002 | 011 | A0A1A2A3A4A5 | D | ------------ | 0\n")
        after = self.app.render()
        self.assertNotEqual(after.tobytes(), before.tobytes())
        self.assertEqual(after.getpixel((20, 82)), tuple(bytes.fromhex(self.app.theme.accent[1:])))
        self.assertEqual(self.app.key_activity.snapshot().keys[0].value, "A0A1A2A3A4A5")

    def test_key_activity_menu_offers_workflows_and_last_activity(self):
        self.app.menu_index = MENU.index("Key activity")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "key_workflows")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_command")
        self.assertEqual(self.app.entry, "hf mf autopwn")
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "key_workflows")
        self.app.handle(Key("ESC"))
        self.app.key_activity.reset("hf iclass chk")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "key_workflows")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "key_activity")

    def test_console_scrollback_stays_readable_during_new_output(self):
        screen = TerminalScreen(cols=20, rows=8, history=100)
        screen.feed("".join(f"line {number}\r\n" for number in range(20)))
        terminal = Mock()
        terminal.alive = True
        terminal.poll.side_effect = [[TerminalEvent("output", "line 20\r\n")], []]
        self.app.terminal = terminal
        self.app.terminal_screen = screen
        self.app.screen = "console"

        self.assertIn("line 19", self.app._console_view_lines())
        self.app.handle(Key("PAGEUP"))
        self.assertGreater(self.app.console_scroll, 0)
        older_view = self.app._console_view_lines()
        self.assertIn("line 11", older_view)
        terminal.send.assert_not_called()

        self.app.tick()
        self.assertEqual(self.app._console_view_lines(), older_view)
        self.app.handle(Key("PAGEDOWN"))
        self.assertEqual(self.app.console_scroll, 1)
        self.app.handle(Key("END"))
        self.assertEqual(self.app.console_scroll, 0)
        self.assertIn("line 20", self.app._console_view_lines())
        terminal.send.assert_not_called()

    def test_console_fn_arrows_scroll_one_line_without_editing_client_input(self):
        screen = TerminalScreen(cols=20, rows=8, history=100)
        screen.feed("".join(f"line {index}\r\n" for index in range(20)))
        terminal = Mock(alive=True)
        self.app.terminal = terminal
        self.app.terminal_screen = screen
        self.app.screen = "console"

        live_view = self.app._console_view_lines()
        self.app.handle(Key("UP"))
        self.assertEqual(self.app.console_scroll, 1)
        self.assertEqual(self.app._console_view_lines()[1:], live_view[:-1])
        self.app.handle(Key("UP"))
        self.assertEqual(self.app.console_scroll, 2)
        self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.console_scroll, 1)
        self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.console_scroll, 0)
        self.app.handle(Key("DOWN"))
        self.assertEqual(self.app.console_scroll, 0)
        self.app.handle(Key("PAGEUP"))
        self.assertEqual(self.app.console_scroll, 8)
        self.app.handle(Key("PAGEDOWN"))
        self.assertEqual(self.app.console_scroll, 0)
        terminal.send.assert_not_called()

    def test_raw_console_capture_is_opt_in_and_preserves_output_beyond_scrollback(self):
        self.assertIsNone(self.app.capture_stream)
        self.app.menu_index = MENU.index("Raw console capture")
        self.app.handle(Key("ENTER"))
        capture = self.app.capture_path
        self.assertEqual(self.app.output_title, "Raw capture on")
        self.assertTrue(capture.is_file())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(capture.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(capture.parent.stat().st_mode), 0o700)

        self.app.handle(Key("ESC"))
        screen = TerminalScreen(cols=20, rows=2, history=3)
        output = "".join(f"line {index}\r\n" for index in range(20))
        terminal = Mock(alive=True)
        terminal.poll.return_value = [TerminalEvent("output", output)]
        self.app.terminal = terminal
        self.app.terminal_screen = screen
        self.app.tick()
        self.assertNotIn("line 0", "\n".join(screen.all_lines()))
        self.assertIn(b"line 0\r\n", capture.read_bytes())

        self.app.menu_index = MENU.index("Raw console capture")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Raw capture saved")
        self.assertIsNone(self.app.capture_stream)
        self.assertIn("upstream client continues its normal session logging", self.app.output_text)
        self.assertEqual(capture.stat().st_size, len(output.encode("utf-8")))

    def test_raw_capture_limit_stops_with_visible_notice(self):
        self.app._start_console_capture()
        terminal = Mock(alive=True)
        terminal.poll.return_value = [TerminalEvent("output", "sixteen characters")]
        self.app.terminal = terminal
        self.app.terminal_screen = TerminalScreen(cols=20, rows=2)
        with patch("pm0.app.MAX_CONSOLE_CAPTURE_BYTES", 5):
            self.app.tick()
        self.assertIsNone(self.app.capture_stream)
        self.assertEqual(self.app.output_title, "Raw capture stopped")
        self.assertIn("32 MiB limit", self.app.output_text)

    def test_files_can_open_upstream_logs_without_copying_them(self):
        logs = self.root / ".proxmark3" / "logs"
        logs.mkdir(parents=True)
        upstream_log = logs / "log_20261213230000.txt"
        upstream_log.write_text("upstream output\n", encoding="utf-8")
        self.app.screen = "files"
        with patch("pm0.app.upstream_logs_path", return_value=logs):
            self.app.handle(Key("L", "l"))
        self.assertEqual(self.app.file_dir, logs)
        self.assertEqual(self.app.file_root, logs)
        self.app.handle(Key("ENTER"))
        self.assertIn("upstream output", self.app.output_text)
        self.assertEqual(upstream_log.read_text(encoding="utf-8"), "upstream output\n")
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "files")
        self.app.handle(Key("W", "w"))
        self.assertEqual(self.app.file_dir, self.app.workspace)
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "home")

    def test_console_forwards_readline_controls_and_horizontal_navigation(self):
        terminal = Mock()
        terminal.alive = True
        self.app.terminal = terminal
        self.app.terminal_screen = TerminalScreen(cols=20, rows=8)
        self.app.screen = "console"
        for name in ("CTRL_A", "CTRL_D", "CTRL_E", "CTRL_L", "CTRL_P", "CTRL_N",
                     "CTRL_ESCAPE", "HOME", "END", "DELETE", "LEFT", "RIGHT"):
            self.app.handle(Key(name))
        self.assertEqual([call.args[0] for call in terminal.send.call_args_list],
                         ["\x01", "\x04", "\x05", "\x0c", "\x10", "\x0e", "\x1b",
                          "\x1b[H", "\x1b[F", "\x1b[3~", "\x1b[D", "\x1b[C"])
        self.app.handle(Key("CTRL_C"))
        terminal.interrupt.assert_called_once_with()

    def test_update_stages_without_switching_client(self):
        self.app.menu_index = MENU.index("Updates")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "updates")
        self.app.row_index = 1
        with patch("pm0.updater.update", return_value="a" * 40), patch("pm0.app.find_client") as find:
            self.app.handle(Key("ENTER"))
            for _ in range(100):
                self.app.tick()
                if not self.app.busy:
                    break
                time.sleep(0.01)
            self.assertFalse(self.app.busy)
            self.assertEqual(self.app.staged_sha, "a" * 40)
            self.assertIn("ready", self.app.output_text)
            find.assert_not_called()

    def test_local_bundle_picker_stages_without_network_or_activation(self):
        folder = self.app.bundle_dirs[0]
        folder.mkdir(parents=True)
        archive = folder / ("pm0-bundle-" + "a" * 40 + "-arm64.tar.gz")
        archive.write_bytes(b"local bundle fixture")
        Path(str(archive) + ".sha256").write_text("test sidecar", encoding="ascii")
        (folder / "unrelated.tar.gz").write_bytes(b"ignore")
        self.app.screen = "updates"
        self.app.row_index = 2
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "bundle_picker")
        self.assertEqual(self.app._local_bundles(), [archive])
        with patch("pm0.updater.update", return_value="a" * 40) as update, \
             patch("pm0.releases.resolve", side_effect=AssertionError("network lookup")) as resolve, \
             patch("pm0.app.find_client") as find:
            self.app.handle(Key("ENTER"))
            for _ in range(100):
                self.app.tick()
                if not self.app.busy:
                    break
                time.sleep(0.01)
            self.assertFalse(self.app.busy)
            update.assert_called_once_with(bundle_path=archive)
            resolve.assert_not_called()
            find.assert_not_called()
        self.assertEqual(self.app.staged_sha, "a" * 40)
        self.assertIsNone(self.app.active)
        self.assertIn("Firmware was not changed", self.app.output_text)

    def test_local_bundle_picker_explains_missing_checksum(self):
        folder = self.app.bundle_dirs[0]
        folder.mkdir(parents=True)
        archive = folder / ("pm0-bundle-" + "b" * 40 + "-arm64.tar.gz")
        archive.write_bytes(b"local bundle fixture")
        self.app.screen = "bundle_picker"
        self.app.bundle_entries = self.app._local_bundles()
        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
        task.assert_not_called()
        self.assertIn(archive.name + ".sha256", self.app.output_text)
        self.assertEqual(self.app.previous_screen, "bundle_picker")

    def test_local_bundle_picker_refreshes_after_offline_copy(self):
        self.app.screen = "updates"
        self.app.row_index = 2
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.bundle_entries, [])
        folder = self.app.bundle_dirs[0]
        archive = folder / ("pm0-bundle-" + "c" * 40 + "-arm64.tar.gz")
        archive.write_bytes(b"copied while picker is open")
        Path(str(archive) + ".sha256").write_text("test sidecar", encoding="ascii")
        self.app.handle(Key("R", "r"))
        self.assertEqual(self.app.bundle_entries, [archive])
        self.assertEqual(self.app.screen, "bundle_picker")

    def test_restarted_app_finds_updaters_latest_same_sha_candidate(self):
        self.app.staged_sha = None
        candidate = self.root / "versions" / ("a" * 40 + "-newer")
        with patch("pm0.updater.staged_candidates", return_value=[("a" * 40, candidate)]) as staged:
            self.app._activate_staged()
        staged.assert_called_once_with()
        self.assertEqual(self.app.staged_sha, "a" * 40)
        self.assertEqual(self.app.screen, "offline_activate_confirm")

    def test_rollback_discards_old_console_and_command_catalog(self):
        old_terminal = Mock()
        self.app.terminal = old_terminal
        self.app.terminal_port = "/dev/ttyACM0"
        self.app.catalog = object()
        self.app.catalog_entries = [object()]
        self.app.selected_command = object()
        self.app.screen = "updates"
        self.app.row_index = 4
        new_client = self.root / "previous-client"
        with patch("pm0.updater.rollback", return_value="b" * 40), \
                patch("pm0.app.find_client", return_value=new_client):
            self.app.handle(Key("ENTER"))
        old_terminal.close.assert_called_once_with()
        self.assertEqual(self.app.client, new_client)
        self.assertIsNone(self.app.catalog)
        self.assertEqual(self.app.catalog_entries, [])
        self.assertIsNone(self.app.selected_command)

    def test_flash_preflight_releases_console_port(self):
        old_terminal = Mock()
        self.app.active = self.app.connections[0]
        self.app.terminal = old_terminal
        self.app.terminal_port = "/dev/ttyACM0"
        self.app.client = self.root / "client"
        with patch.object(self.app, "_task") as task:
            self.app._prepare_flash(("RDV4 fullimage", "rdv4", "fullimage", False))
        old_terminal.close.assert_called_once_with()
        self.assertIsNone(self.app.terminal)
        task.assert_called_once()

    def test_rdv4_preflight_uses_only_verified_bundle_legacy_probe(self):
        self.app.active = Connection("RDV4", "/dev/ttyACM0", "usb")
        self.app.client = self.root / "client"
        bundle = SimpleNamespace(client=self.app.client, path=self.root,
                                 legacy_rdv4_probe=self.root / "legacy-client")
        identity = object()
        with patch.object(self.app, "_task") as task, \
             patch("pm0.updater.active_bundle", return_value=bundle), \
             patch("pm0.flash.probe_device", return_value=identity) as probe, \
             patch("pm0.flash.prepare_flash", return_value="reviewed-plan") as prepare:
            self.app._prepare_flash(("RDV4 fullimage", "rdv4", "fullimage", False))
            self.assertEqual(task.call_args.args[0], "flash_plan")
            self.assertEqual(task.call_args.args[1](), "reviewed-plan")
        probe.assert_called_once_with(self.app.client, "/dev/ttyACM0",
                                      legacy_rdv4_bundle=bundle)
        prepare.assert_called_once_with(bundle.path, "rdv4", "/dev/ttyACM0",
                                        "fullimage", identity, first_flash=False)

    def test_stable_bwm_action_explains_missing_firmware_before_probing(self):
        self.app.active = Connection("PM5", "/dev/ttyACM0", "usb")
        self.app.client = self.root / "client"
        bundle = SimpleNamespace(client=self.app.client,
                                 manifest={"profiles": {"pm5": {"bwm": None}}})
        with patch("pm0.updater.active_bundle", return_value=bundle), \
                patch.object(self.app, "_task") as task:
            self.app._prepare_flash(("PM5 BWM module", "bwm", "upgrade", False))
        task.assert_not_called()
        self.assertEqual(self.app.output_title, "BWM image unavailable")

    def test_bootloader_port_can_change_before_first_flash_step(self):
        self.app.flash_plan = SimpleNamespace(port="/dev/ttyACM0", mode="both")
        self.app.discover = lambda: [Connection("Reconnected PM5", "/dev/ttyACM1", "usb")]
        self.app.screen = "flash_confirm"
        with patch.object(self.app, "_start_flash") as start:
            self.app.handle(Key("ENTER"))
            self.assertEqual(self.app.screen, "flash_start_select")
            self.app.handle(Key("ENTER"))
            start.assert_called_once_with("/dev/ttyACM1")

    def test_legacy_fullimage_selects_bootloader_usb_before_flash(self):
        self.app.flash_plan = SimpleNamespace(port="/dev/ttyACM0", mode="fullimage",
                                              legacy_fullimage=True)
        self.app.discover = lambda: [Connection("Reconnected RDV4", "/dev/ttyACM1", "usb")]
        self.app.screen = "flash_confirm"
        with patch.object(self.app, "_start_flash") as start:
            self.app.handle(Key("ENTER"))
            self.assertEqual(self.app.screen, "flash_start_select")
            self.app.handle(Key("ENTER"))
            start.assert_called_once_with("/dev/ttyACM1")

    def test_flash_review_pages_before_starting_a_long_plan(self):
        self.app.flash_plan = SimpleNamespace(port="/dev/ttyACM0", mode="fullimage")
        self.app.output_lines = [f"instruction {index}" for index in range(12)]
        self.app.screen = "flash_confirm"
        with patch.object(self.app, "_start_flash") as start:
            self.app.handle(Key("ENTER"))
            self.assertEqual(self.app.scroll, 4)
            start.assert_not_called()
            self.app.handle(Key("UP"))
            self.assertEqual(self.app.scroll, 3)
            self.app.handle(Key("DOWN"))
            self.app.handle(Key("ENTER"))
            start.assert_called_once_with("/dev/ttyACM0")

    def test_pm5_wireless_fullimage_requires_prior_usb_setup_acknowledgement(self):
        self.app.active = Connection("PM5 BWM", "ble:01:23:45:67:89:AB", "ble")
        self.app.screen = "flash"
        later = ("PM5 later full image", "pm5", "fullimage", False)
        self.assertLess(FLASH_CHOICES.index(("PM5 first USB setup", "pm5", "both", True)),
                        FLASH_CHOICES.index(later))
        self.app.row_index = FLASH_CHOICES.index(later)
        with patch.object(self.app, "_prepare_flash") as prepare:
            self.app.handle(Key("ENTER"))
            self.assertEqual(self.app.screen, "flash_wireless_prior_confirm")
            prepare.assert_not_called()
            self.app.handle(Key("ESC"))
            prepare.assert_not_called()
            self.app.row_index = FLASH_CHOICES.index(later)
            self.app.handle(Key("ENTER"))
            self.app.handle(Key("ENTER"))
            prepare.assert_called_once_with(later)

    def test_reenumerated_usb_port_can_be_selected_for_flash_steps(self):
        self.app.discover = lambda: [Connection("Reconnected PM5", "/dev/ttyACM1", "usb")]
        self.app.flash_plan = SimpleNamespace(
            port="/dev/ttyACM0",
            evidence=SimpleNamespace(usb_serial=None, usb_product="PM5"),
        )
        self.app.flash_session = SimpleNamespace(active_port="/dev/ttyACM0", state="awaiting_reconnect", close=lambda: None)
        self.app._select_reconnect_port()
        self.assertEqual(self.app.screen, "flash_reconnect_select")
        with patch.object(self.app, "_continue_flash") as resume:
            self.app.handle(Key("ENTER"))
            resume.assert_called_once_with("/dev/ttyACM1")
        self.app.flash_session.state = "awaiting_verification"
        self.app._select_verify_port()
        self.assertEqual(self.app.screen, "flash_verify_select")
        identity = SimpleNamespace(product="PM5", serial=None)
        with patch("pm0.app.probe_usb_identity", return_value=identity), patch.object(self.app, "_verify_flash") as verify:
            self.app.handle(Key("ENTER"))
            self.assertEqual(self.app.screen, "flash_same_device_confirm")
            verify.assert_not_called()
            self.app.handle(Key("ENTER"))
            verify.assert_called_once_with("/dev/ttyACM1", confirmed_same_device=True)

    def test_uncertain_bwm_upload_requires_live_status_check_before_retry(self):
        endpoint = "ble:01:23:45:67:89:AB"
        self.app.flash_plan = SimpleNamespace(port=endpoint)
        session = Mock()
        session.state = "awaiting_verification"
        session.active_port = endpoint
        session.poll.return_value = [FlashEvent(
            "awaiting_verification_unknown",
            "BWM upload ended without final confirmation.", "bwm", 1,
        )]
        self.app.flash_session = session
        self.app.screen = "flash_progress"

        self.app.tick()
        self.assertEqual(self.app.screen, "flash_verify_pending")
        self.assertEqual(self.app.output_title, "BWM result unconfirmed")
        self.assertIn("Check the running BWM version before retrying", self.app.output_text)
        session.close.assert_not_called()

        with patch.object(self.app, "_task") as task:
            self.app.handle(Key("ENTER"))
            self.assertEqual(task.call_args.args[0], "flash_verify")
            task.call_args.args[1]()
        session.verify_after_reconnect.assert_called_once_with(endpoint, confirmed_same_device=False)

    def test_flash_progress_does_not_interrupt_an_active_write(self):
        session = Mock()
        session.state = "running"
        session.awaiting_prompt = False
        self.app.flash_session = session
        self.app.flash_log = "Upstream flasher output"
        self.app.screen = "flash_progress"

        self.app.handle(Key("CTRL_C"))
        session.interrupt.assert_not_called()
        session.close.assert_not_called()
        self.assertEqual(self.app.screen, "flash_progress")
        self.assertIn("Keep device and Cardputer power connected", self.app.output_text)

        session.state = "awaiting_reconnect"
        self.app.handle(Key("CTRL_C"))
        session.interrupt.assert_called_once_with()
        session.close.assert_called_once_with()
        self.assertIsNone(self.app.flash_session)
        self.assertEqual(self.app.output_title, "Flash cancelled")

    def test_flash_confirmation_can_be_declined_before_write(self):
        session = Mock()
        session.state = "running"
        session.awaiting_prompt = True
        self.app.flash_session = session
        self.app.screen = "flash_progress"

        self.app.handle(Key("CTRL_C"))
        session.interrupt.assert_called_once_with()
        session.close.assert_called_once_with()
        self.assertIsNone(self.app.flash_session)
        self.assertEqual(self.app.output_title, "Flash cancelled")

    def test_flash_prompt_race_does_not_close_the_app(self):
        session = Mock()
        session.state = "running"
        session.awaiting_prompt = True
        session.send.side_effect = RuntimeError("Supervisor prompt already ended")
        self.app.flash_session = session
        self.app.screen = "flash_progress"

        self.app.handle(Key("ENTER"))
        self.assertIs(self.app.flash_session, session)
        self.assertEqual(self.app.screen, "flash_progress")
        self.assertEqual(self.app.output_title, "Flash prompt unavailable")

    def test_flash_progress_answers_only_a_visible_upstream_prompt(self):
        session = Mock()
        session.state = "running"
        session.awaiting_prompt = False
        self.app.flash_session = session
        self.app.screen = "flash_progress"

        self.app.handle(Key("ENTER"))
        session.send.assert_not_called()
        self.assertIn("Wait for the upstream confirmation prompt", self.app.output_text)

        session.awaiting_prompt = True
        self.app.handle(Key("ENTER"))
        session.send.assert_called_once_with("\n")

    def test_bootloader_without_serial_requires_separate_identity_confirmation(self):
        self.app.flash_plan = SimpleNamespace(
            evidence=SimpleNamespace(usb_serial=None, usb_product="PM5"),
        )
        self.app.flash_session = SimpleNamespace(poll=lambda: [], close=lambda: None,
                                                 active_usb_generation="usb:1")
        bootloader = SimpleNamespace(port="/dev/ttyACM1", product="PM5 Bootloader",
                                     serial=None, usb_generation="usb:2")
        self.app.results.put(("flash_reconnect", bootloader, None))
        self.app.tick()
        self.assertEqual(self.app.screen, "flash_same_device_confirm")
        self.assertIn("same physical Proxmark", self.app.output_text)
        with patch.object(self.app, "_confirm_reconnect") as confirm:
            self.app.handle(Key("ENTER"))
            confirm.assert_called_once_with()

    def test_matching_serial_without_reenumeration_evidence_requires_confirmation(self):
        self.app.flash_plan = SimpleNamespace(
            evidence=SimpleNamespace(usb_serial="serial-1", usb_product="PM5"),
        )
        self.app.flash_session = SimpleNamespace(poll=lambda: [], close=lambda: None,
                                                 active_usb_generation=None)
        bootloader = SimpleNamespace(port="/dev/ttyACM1", product="PM5 Bootloader",
                                     serial="serial-1", usb_generation=None)
        with patch.object(self.app, "_resume_flash") as resume:
            self.app.results.put(("flash_reconnect", bootloader, None))
            self.app.tick()
        self.assertEqual(self.app.screen, "flash_same_device_confirm")
        resume.assert_not_called()

    def test_unchanged_usb_generation_blocks_flash_reconnect(self):
        self.app.flash_plan = SimpleNamespace(
            evidence=SimpleNamespace(usb_serial="serial-1", usb_product="PM5"),
        )
        self.app.flash_session = SimpleNamespace(poll=lambda: [], close=lambda: None,
                                                 active_usb_generation="usb:2")
        bootloader = SimpleNamespace(port="/dev/ttyACM1", product="PM5 Bootloader",
                                     serial="serial-1", usb_generation="usb:2")
        with patch.object(self.app, "_resume_flash") as resume:
            self.app.results.put(("flash_reconnect", bootloader, None))
            self.app.tick()
        self.assertEqual(self.app.output_title, "Reconnect blocked")
        resume.assert_not_called()

    def test_reconnect_confirmation_rejects_identity_change_before_second_image(self):
        self.app.flash_session = SimpleNamespace(poll=lambda: [], close=lambda: None)
        self.app.pending_bootloader = SimpleNamespace(port="/dev/ttyACM1", serial="serial-1",
                                                       usb_generation="usb:2")
        newer = SimpleNamespace(port="/dev/ttyACM1", serial="serial-1", usb_generation="usb:3")
        with patch.object(self.app, "_resume_flash") as resume:
            self.app.results.put(("flash_reconnect_confirmed", newer, None))
            self.app.tick()
        self.assertEqual(self.app.output_title, "USB identity changed")
        resume.assert_not_called()

    def test_first_flash_confirmation_rejects_new_usb_generation(self):
        self.app.pending_start_port = "/dev/ttyACM1"
        self.app.pending_start_serial = "serial-1"
        self.app.pending_start_generation = "usb:2"
        checked = SimpleNamespace(plan=SimpleNamespace(port="/dev/ttyACM1"),
                                  needs_same_device_confirmation=True,
                                  usb_serial="serial-1", usb_generation="usb:3")
        with patch.object(self.app, "_launch_flash") as launch:
            self.app.results.put(("flash_start_confirmed", checked, None))
            self.app.tick()
        self.assertEqual(self.app.output_title, "USB identity changed")
        launch.assert_not_called()

    def test_pm5_core_flash_does_not_claim_bwm_verified_when_deferred(self):
        session = Mock()
        session.plan = SimpleNamespace(model="pm5", mode="both",
                                       bundle=SimpleNamespace(manifest={"profiles": {"pm5": {"bwm": "bwm.bin"}}}))
        session.poll.return_value = []
        self.app.flash_session = session
        verification = SimpleNamespace(
            port="/dev/ttyACM0", revision_match=True, complete=False,
            bootrom_match=True, os_match=True, fpga_match=True,
            bwm_match=None, bwm_deferred=True,
        )
        self.app.results.put(("flash_verify", verification, None))
        self.app.tick()
        self.assertEqual(self.app.output_title, "PM5 core verified")
        self.assertIn("BWM: unproved", self.app.output_text)
        self.assertIn("BWM module upgrade", self.app.output_text)
        session.close.assert_called_once_with()

    def test_stable_pm5_verification_explains_missing_bwm_image(self):
        session = Mock()
        session.plan = SimpleNamespace(model="pm5", mode="both",
                                       bundle=SimpleNamespace(manifest={"profiles": {"pm5": {"bwm": None}}}))
        session.poll.return_value = []
        self.app.flash_session = session
        verification = SimpleNamespace(
            port="/dev/ttyACM0", revision_match=True, complete=False,
            bootrom_match=True, os_match=True, fpga_match=None,
            bwm_match=None, bwm_deferred=True,
        )
        self.app.results.put(("flash_verify", verification, None))
        self.app.tick()
        self.assertEqual(self.app.output_title, "PM5 checks incomplete")
        self.assertIn("no bundled BWM firmware image", self.app.output_text)
        self.assertIn("FPGA: unproved", self.app.output_text)
        session.close.assert_called_once_with()

    def test_legacy_fullimage_verification_names_os_and_unchanged_bootrom(self):
        session = Mock()
        session.plan = SimpleNamespace(model="rdv4", mode="fullimage", legacy_fullimage=True)
        session.poll.return_value = []
        self.app.flash_session = session
        verification = SimpleNamespace(port="/dev/ttyACM1", revision_match=True, complete=True)
        self.app.results.put(("flash_verify", verification, None))
        self.app.tick()
        self.assertEqual(self.app.output_title, "RDV4 OS verified; bootrom unchanged")
        self.assertIn("OS revision matches", self.app.output_text)
        self.assertIn("bootrom was not written", self.app.output_text)
        session.close.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
