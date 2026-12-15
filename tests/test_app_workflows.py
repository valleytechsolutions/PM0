"""The guided workflow UI must keep the selected client and confirmation boundary."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from pm0.app import App, MENU
from pm0.backend import Connection
from pm0.catalog import Catalog, CommandEntry
from pm0.keys import Key
from pm0.workflows import WORKFLOWS, WORKFLOW_CATEGORIES, workflows_by_category


class FieldWorkflowAppTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.app = App(
            discover=lambda: [Connection("Proxmark USB", "/dev/ttyACM0", "usb")],
            client=False,
            config=root / "connections.json",
            theme_file=root / "settings.json",
            workspace=root / "workspace",
        )

    def select(self, command: str):
        category = next(category for category in WORKFLOW_CATEGORIES
                        if any(item.command == command for item in workflows_by_category(category)))
        self.app._screen("home")
        self.app.menu_index = MENU.index("Field workflows")
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "workflow_categories")
        self.app.row_index = WORKFLOW_CATEGORIES.index(category)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "workflow_list")
        self.app.row_index = next(i for i, item in enumerate(workflows_by_category(category))
                                  if item.command == command)
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.selected_workflow.command, command)
        self.assertEqual(self.app.screen, "workflow_detail")

    def attach_client(self):
        self.app.active = Connection("Proxmark USB", "/dev/ttyACM0", "usb")
        self.app.client = Path(self.temp.name) / "proxmark3"
        self.app.catalog = Catalog(tuple(CommandEntry(item.command, "", "")
                                         for item in WORKFLOWS))
        self.app.terminal = Mock(alive=True)
        self.app.terminal_port = "/dev/ttyACM0"

    def test_menu_pages_and_returns_to_selected_workflow(self):
        self.app.menu_index = MENU.index("Field workflows")
        self.app.handle(Key("ENTER"))
        self.app.row_index = WORKFLOW_CATEGORIES.index("Read and save")
        self.app.handle(Key("ENTER"))
        guides = workflows_by_category("Read and save")
        self.app.handle(Key("RIGHT"))
        self.assertEqual(self.app.row_index, min(5, len(guides) - 1))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.render().size, (320, 170))
        selected = self.app.selected_workflow
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "entry_workflow_command")
        self.assertEqual(self.app.entry, selected.prefill)
        self.app.handle(Key("ESC"))
        self.app.handle(Key("ESC"))
        self.assertEqual(self.app.screen, "workflow_list")
        self.assertEqual(self.app.row_index, min(5, len(guides) - 1))

    def test_read_workflow_uses_selected_terminal(self):
        self.select("lf search")
        self.attach_client()
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_once_with("lf search")
        self.assertEqual(self.app.screen, "field_activity")
        self.assertEqual(self.app.field_session.command, "lf search")

    def test_tag_write_requires_valid_input_and_explicit_confirmation(self):
        command = "lf em 410x clone"
        self.select(command)
        self.attach_client()
        self.app.handle(Key("ENTER"))
        self.app.entry = command + " --id BAD"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Check workflow input")
        self.app.terminal.send_line.assert_not_called()

        self.app.handle(Key("ESC"))
        self.app.handle(Key("ENTER"))
        exact = command + " --id 0F0368568B"
        self.app.entry = exact
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.screen, "workflow_confirm")
        self.app.terminal.send_line.assert_not_called()
        self.app.handle(Key("ESC"))
        self.app.terminal.send_line.assert_not_called()

        self.app.handle(Key("ENTER"))
        self.app.entry = exact
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_once_with(exact)

    def test_missing_connection_or_upstream_command_does_not_run(self):
        self.select("lf search")
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Select a Proxmark")

        self.app.handle(Key("ESC"))
        self.attach_client()
        self.app.catalog = Catalog(())
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Unavailable command")
        self.app.terminal.send_line.assert_not_called()

    def test_guide_requires_selected_client_catalog_on_first_use(self):
        self.select("lf search")
        self.attach_client()
        self.app.catalog = None
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Catalog unavailable")
        self.app.terminal.send_line.assert_not_called()

    def test_offline_trace_and_sample_guides_keep_device_requirement_precise(self):
        self.select("trace list")
        self.attach_client()
        self.app.active = None
        self.app.terminal_port = None
        self.app.handle(Key("ENTER"))
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_once_with("trace list -t 14a -c")

        self.app.terminal.send_line.reset_mock()
        self.select("trace save")
        self.app.handle(Key("ENTER"))
        self.app.entry = "trace save -f capture"
        self.app.handle(Key("ENTER"))
        self.assertEqual(self.app.output_title, "Select a Proxmark")
        self.app.terminal.send_line.assert_not_called()

        self.select("trace save")
        self.app.handle(Key("ENTER"))
        self.app.entry = "trace save -1 -f capture"
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_once_with("trace save -1 -f capture")

        self.app.terminal.send_line.reset_mock()
        self.select("data save")
        self.app.handle(Key("ENTER"))
        self.app.entry = "data save -f samples"
        self.app.handle(Key("ENTER"))
        self.app.terminal.send_line.assert_called_once_with("data save -f samples")


if __name__ == "__main__":
    unittest.main()
