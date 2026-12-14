import os
from pathlib import Path
import sys
import tempfile
import unittest

from pm0.terminal import ProcessSession, TerminalScreen, TerminalSession


class ScreenTests(unittest.TestCase):
    def test_readline_style_carriage_return_and_erase(self):
        screen = TerminalScreen(cols=20, rows=3)
        screen.feed("pm3> hello\r\x1b[2Kpm3> world")
        self.assertEqual(screen.lines()[0], "pm3> world")

    def test_scroll_and_cursor_motion(self):
        screen = TerminalScreen(cols=10, rows=2)
        screen.feed("first\r\nsecond\r\nthird")
        self.assertEqual(screen.history[0], "first")
        self.assertEqual(screen.scroll_count, 1)
        self.assertEqual(screen.lines(), ["second", "third"])
        screen.feed("\x1b[1A\rX")
        self.assertEqual(screen.lines()[0], "Xecond")

    def test_osc_and_colors_are_not_rendered_as_text(self):
        screen = TerminalScreen(cols=15, rows=2)
        screen.feed("\x1b]0;title\x07\x1b[32mgreen\x1b[0m")
        self.assertEqual(screen.lines()[0], "green")


class ProcessTests(unittest.TestCase):
    def test_client_pty_geometry_matches_rendered_screen(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            client = root / "proxmark3"
            client.write_bytes(b"client")
            session = TerminalSession.for_client(client, "/dev/ttyACM0", cwd=root,
                                                 cols=50, rows=8)
            self.assertEqual((session.cols, session.rows), (50, 8))

    def test_client_pty_can_run_offline_without_a_device_port(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            client = root / "proxmark3"
            client.write_bytes(b"client")
            offline = TerminalSession.for_client(client, None, cwd=root)
            online = TerminalSession.for_client(client, "/dev/ttyACM0", cwd=root)
            self.assertEqual(offline.argv, (str(client), "-f"))
            self.assertEqual(online.argv, (str(client), "-p", "/dev/ttyACM0", "-f"))

    def test_rejects_multiline_send_line(self):
        session = ProcessSession([sys.executable, "-V"])
        with self.assertRaises(ValueError):
            session.send_line("one\ntwo")

    @unittest.skipUnless(os.name == "posix", "PTY requires Linux")
    def test_generic_process_has_tty_and_accepts_prompt_reply(self):
        with tempfile.TemporaryDirectory() as temp:
            code = "import sys; print(sys.stdin.isatty(), flush=True); print(input('Continue? '), flush=True)"
            session = ProcessSession([sys.executable, "-c", code], cwd=Path(temp)).start()
            try:
                session.send_line("YES")
                self.assertEqual(session.wait(5), 0)
                output = "".join(event.text for event in session.poll() if event.kind == "output")
                self.assertIn("True", output)
                self.assertIn("YES", output)
            finally:
                session.close()

    @unittest.skipUnless(os.name == "posix", "PTY requires Linux")
    def test_early_output_is_not_lost_during_pty_startup(self):
        # The old reader could hit EIO while the child had not yet opened the
        # slave, then return only the bytes sent by the parent to the PTY.
        for _ in range(12):
            session = ProcessSession([
                sys.executable, "-c", "import sys; print('READY', sys.stdout.isatty(), flush=True)"
            ]).start()
            try:
                self.assertEqual(session.wait(5), 0)
                events = session.poll()
                output = "".join(event.text for event in events if event.kind == "output")
                self.assertIn("READY True", output)
                self.assertTrue(any(event.kind == "exit" and event.returncode == 0 for event in events))
            finally:
                session.close()


if __name__ == "__main__":
    unittest.main()
