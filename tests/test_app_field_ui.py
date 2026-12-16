"""Field screens keep RRG commands, saved evidence, and write checks distinct."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pm0.app import App, MENU
from pm0.backend import Connection
from pm0.catalog import Catalog, CommandEntry
from pm0.keys import Key
from pm0.terminal import TerminalEvent
from pm0.workflows import WORKFLOWS


EM_ID = "0F0368568B"
EM_OUTPUT = f"[+] EM 410x ID {EM_ID}\n"
HF_UID = "04221DCAA36581"
HF_OUTPUT = "[+]  UID: 04 22 1D CA A3 65 81\n"
HF_OTHER_OUTPUT = "[+]  UID: 04 22 1D CA A3 65 82\n"


def guide(key):
    return next(item for item in WORKFLOWS if item.key == key)


class FieldScreenTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.app = App(
            discover=lambda: [Connection("Proxmark USB", "/dev/ttyACM0", "usb")],
            client=False,
            config=self.root / "connections.json",
            theme_file=self.root / "settings.json",
            workspace=self.workspace,
        )
        self.app.active = Connection("Proxmark USB", "/dev/ttyACM0", "usb")
        self.app.client = self.root / "proxmark3"
        self.app.catalog = Catalog(tuple(CommandEntry(item.command, "", "")
                                         for item in WORKFLOWS))
        self.app.terminal = Mock(alive=True)
        self.app.terminal.poll.return_value = []
        self.app.terminal_port = "/dev/ttyACM0"

    def read(self, text=EM_OUTPUT):
        self.app.selected_workflow = guide("lf_search")
        self.app._screen("workflow_detail")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.entry, "lf search")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "field_activity")
        self.app.terminal.send_line.assert_called_with("lf search")
        self.output(text)

    def output(self, text):
        self.app.terminal.poll.return_value = [TerminalEvent("output", text)]
        self.assertTrue(self.app.tick())
        self.app.terminal.poll.return_value = []

    def read_hf(self):
        self.app.selected_workflow = guide("hf_14a_reader")
        self.app._screen("workflow_detail")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.entry, "hf 14a reader -@")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "field_activity")
        self.app.terminal.send_line.assert_called_once_with("hf 14a reader -@")
        self.output(HF_OUTPUT)
        self.assertEqual(len(self.app.tag_notebook.records), 1)
        self.app.handle(Key("N", "n"))
        self.assertEqual(self.app.screen, "tags")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "tag_detail")

    def confirm_readback(self, command, *, stale_output=None):
        old_terminal = self.app.terminal
        if stale_output is not None:
            old_terminal.poll.return_value = [TerminalEvent("output", stale_output)]
        old_polls = old_terminal.poll.call_count
        new_terminal = Mock(alive=True)
        new_terminal.poll.return_value = []
        graph = Mock(path=self.root / "graphics.sock")
        graph.poll.return_value = []
        with (patch("pm0.graphics.GraphicsServer") as graphics,
              patch("pm0.graphics.default_socket_path", return_value=graph.path),
              patch("pm0.terminal.TerminalSession.for_client", return_value=new_terminal) as factory):
            graphics.return_value.start.return_value = graph
            self.app.handle(Key("ENTER"))
            factory.assert_called_once()
        old_terminal.close.assert_called_once()
        new_terminal.start.assert_called_once()
        new_terminal.send_line.assert_called_once_with(command)
        self.assertIs(self.app.terminal, new_terminal)
        self.assertEqual(self.app.screen, "field_activity")
        self.assertEqual(self.app.field_verification, "unverified")
        if stale_output is not None:
            # The old session may still have queued output; it must never be
            # polled into the fresh readback after the terminal handoff.
            self.app.tick()
            self.assertEqual(old_terminal.poll.call_count, old_polls)
            self.assertEqual(self.app.field_verification, "unverified")
            self.assertEqual(self.app.field_session.snapshot().raw_text, "")
        return new_terminal

    def test_guided_lf_read_shows_source_output_and_saves_only_on_request(self):
        self.read("[+] EM 410x ID 0F03")
        self.assertEqual(self.app.tag_notebook.records, ())
        self.output("68568B\n")
        self.assertEqual(len(self.app.tag_notebook.records), 1)
        record = self.app.tag_notebook.records[0]
        self.assertEqual((record.protocol, record.identifier), ("EM410X", EM_ID))
        self.assertEqual(self.app.field_session.snapshot().status, "running")
        self.assertIn(EM_ID, self.app.field_session.snapshot().raw_text)
        self.assertEqual(self.app.render().size, (320, 170))
        self.assertFalse((self.workspace / "sessions").exists())
        self.assertFalse((self.workspace / "tags" / "records.json").exists())

        self.app.handle(Key("S", "s"))
        self.assertEqual(self.app.output_title, "Field session saved")
        session = next((self.workspace / "sessions").glob("field-*.json"))
        payload = json.loads(session.read_text(encoding="utf-8"))
        self.assertEqual(payload["command"], "lf search")
        self.assertEqual(payload["endpoint"], "/dev/ttyACM0")
        self.assertEqual(payload["outcome"], "unverified")
        self.assertFalse((self.workspace / "tags" / "records.json").exists())

        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "field_activity")
        self.app.handle(Key("N", "n"))
        self.assertEqual(self.app.screen, "tags")
        self.app.handle(Key("S", "s"))
        self.assertEqual(self.app.output_title, "Tags saved")
        notebook = json.loads((self.workspace / "tags" / "records.json").read_text(encoding="utf-8"))
        self.assertEqual(notebook["records"][0]["identifier"], EM_ID)

    def test_notebook_clone_requires_editor_and_separate_write_confirmation(self):
        self.read()
        self.app.handle(Key("N", "n"))
        self.assertEqual(self.app.screen, "tags")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "tag_detail")
        self.app.handle(Key("C", "c"))
        self.assertEqual(self.app.screen, "entry_workflow_command")
        self.assertEqual(self.app.entry, f"lf em 410x clone --id {EM_ID}")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "workflow_confirm")
        self.app.terminal.send_line.assert_called_once_with("lf search")
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "tag_detail")
        self.app.terminal.send_line.assert_called_once_with("lf search")

        self.app.handle(Key("C", "c"))
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "field_activity")
        self.app.terminal.send_line.assert_called_with(f"lf em 410x clone --id {EM_ID}")
        self.assertEqual(self.app.terminal.send_line.call_count, 2)
        self.assertEqual(self.app.last_clone_tag.identifier, EM_ID)
        self.assertEqual(self.app.field_session.snapshot().status, "running")

    def test_readback_requires_separate_read_and_marks_ambiguous_output_unverified(self):
        self.app.tag_notebook.observe("lf search", EM_OUTPUT)
        record = self.app.tag_notebook.records[0]
        self.app._prepare_tag_verify(record, back="tag_detail")
        self.app.handle(Key("ESC"))
        self.app.terminal.send_line.assert_not_called()
        self.app._prepare_tag_verify(record, back="tag_detail")
        self.confirm_readback("lf search", stale_output=EM_OUTPUT)
        self.output(EM_OUTPUT)
        self.assertEqual(self.app.field_verification, "unverified")
        self.output("[usb] pm3 --> ")
        self.assertEqual(self.app.field_verification, "matched")
        self.output("[+] EM 410x ID 1111111111\n")
        self.assertEqual(self.app.field_verification, "unverified")

        self.app._prepare_tag_verify(record, back="field_activity")
        self.confirm_readback("lf search")
        self.output("[+] EM 410x ID 1111111111\n")
        self.assertEqual(self.app.field_verification, "unverified")
        self.output("[usb] pm3 --> ")
        self.assertEqual(self.app.field_verification, "mismatched")

    def test_edited_clone_value_is_not_attributed_to_original_notebook_record(self):
        self.read()
        self.app.handle(Key("N", "n"))
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("C", "c"))
        self.app.entry = "lf em 410x clone --id 1111111111"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "workflow_confirm")
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_with("lf em 410x clone --id 1111111111")
        self.assertIsNone(self.app.last_clone_tag)

    def test_leaving_guided_screen_stops_attributing_raw_console_output(self):
        self.read()
        self.assertEqual(len(self.app.tag_notebook.records), 1)
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "console")
        self.assertIsNone(self.app.field_session)
        self.output("[+] EM 410x ID 1111111111\n")
        self.assertEqual(len(self.app.tag_notebook.records), 1)
        self.app.handle(Key("A", "a"))
        self.app.terminal.send.assert_called_with("a")

    def test_tag_notebook_menu_is_available_offline_without_sending_commands(self):
        self.app.active = None
        self.app.menu_index = MENU.index("Tag notebook")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "tags")
        self.assertEqual(self.app.render().size, (320, 170))
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "home")
        self.app.terminal.send_line.assert_not_called()

    def test_missing_command_in_selected_client_catalog_blocks_guide(self):
        self.app.catalog = Catalog(())
        self.app.selected_workflow = guide("lf_search")
        self.app._screen("workflow_detail")
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Unavailable command")
        self.app.terminal.send_line.assert_not_called()

    def test_missing_version_catalog_blocks_guide_before_commands_are_opened(self):
        self.app.catalog = None
        self.app.selected_workflow = guide("lf_search")
        self.app._screen("workflow_detail")
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Catalog unavailable")
        self.app.terminal.send_line.assert_not_called()

    def test_hf_uid_history_saves_evidence_without_clone_or_emulation(self):
        self.read_hf()
        record = self.app.tag_notebook.records[0]
        self.assertEqual((record.protocol, record.identifier, record.source_command),
                         ("ISO14443A", HF_UID, "hf 14a reader"))
        self.assertIn("UID:", record.raw_output)
        self.assertEqual(self.app.render().size, (320, 170))
        for action in ("C", "E"):
            self.app.handle(Key(action, action.lower()))
            self.assertEqual(self.app.output_title, "No supported command")
            self.app.terminal.send_line.assert_called_once_with("hf 14a reader -@")
            self.app.handle(Key("ESC"))
            self.assertEqual(self.app.screen, "tag_detail")

        self.assertFalse((self.workspace / "tags" / "records.json").exists())
        self.app.handle(Key("S", "s"))
        self.assertEqual(self.app.output_title, "Tags saved")
        saved = json.loads((self.workspace / "tags" / "records.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["records"][0]["protocol"], "ISO14443A")
        self.assertEqual(saved["records"][0]["identifier"], HF_UID)

    def test_hf_uid_readback_requires_separate_reader_and_unambiguous_uid(self):
        self.read_hf()
        record = self.app.tag_notebook.records[0]
        self.app.handle(Key("V", "v"))
        self.assertEqual(self.app.screen, "tag_verify_confirm")
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "tag_detail")
        self.app.terminal.send_line.assert_called_once_with("hf 14a reader -@")

        self.app.handle(Key("V", "v"))
        self.confirm_readback("hf 14a reader", stale_output=HF_OUTPUT)
        self.output(HF_OUTPUT)
        self.assertEqual(self.app.field_verification, "unverified")
        self.output("[usb] pm3 --> ")
        self.assertEqual(self.app.field_verification, "matched")
        self.output(HF_OTHER_OUTPUT)
        self.assertEqual(self.app.field_verification, "unverified")

        self.app._prepare_tag_verify(record, back="field_activity")
        self.confirm_readback("hf 14a reader")
        self.output(HF_OTHER_OUTPUT)
        self.assertEqual(self.app.field_verification, "unverified")
        self.output("[usb] pm3 --> ")
        self.assertEqual(self.app.field_verification, "mismatched")

    def test_corrupt_existing_tag_file_blocks_save_without_overwriting_bytes(self):
        path = self.workspace / "tags" / "records.json"
        path.parent.mkdir(parents=True)
        original = b"{broken notebook data"
        path.write_bytes(original)
        app = App(
            discover=lambda: [],
            client=False,
            config=self.root / "other-connections.json",
            theme_file=self.root / "other-settings.json",
            workspace=self.workspace,
        )
        self.addCleanup(app.close)
        self.assertIsNotNone(app.tag_store_error)
        app.tag_notebook.observe("lf search", EM_OUTPUT)
        self.assertEqual(len(app.tag_notebook.records), 1)
        app.menu_index = MENU.index("Tag notebook")
        app.handle(Key("ENTER"))
        app.handle(Key("S", "s"))
        self.assertEqual(app.output_title, "Tag save blocked")
        self.assertEqual(path.read_bytes(), original)

    def test_symlinked_workspace_keeps_app_running_with_notebook_save_blocked(self):
        target = self.root / "actual-workspace"
        target.mkdir()
        linked = self.root / "linked-workspace"
        try:
            linked.symlink_to(target, target_is_directory=True)
        except OSError:
            self.skipTest("Directory symlinks are unavailable")
        app = App(discover=lambda: [], client=False,
                  config=self.root / "link-connections.json",
                  theme_file=self.root / "link-settings.json", workspace=linked)
        self.addCleanup(app.close)
        self.assertIsNotNone(app.tag_store_error)
        self.assertIsNone(app.tag_notebook.path)
        app.menu_index = MENU.index("Tag notebook")
        app.handle(Key("ENTER"))
        app.handle(Key("S", "s"))
        self.assertEqual(app.output_title, "Tag save blocked")
        self.assertEqual(list(target.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
