"""Persistent, interactive PTY sessions for the upstream Proxmark client.

The upstream client checks isatty() and uses readline/flash confirmation only
when attached to a real TTY. A pipe or a one-shot ``-c`` process cannot provide
the same behavior. ``ProcessSession`` also runs the upstream flash wrappers and
bluetoothctl with identical terminal semantics.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections import deque
import errno
import json
import os
from pathlib import Path
from queue import Empty, Queue
import signal
import struct
import subprocess
import sys
from threading import Thread
from typing import Mapping, Sequence


_CHILD = r"""
import fcntl, json, os, signal, sys, termios
slave, cwd, argv, ready_fd = json.loads(sys.argv[1])
os.setsid()
fd = os.open(slave, os.O_RDWR)
fcntl.ioctl(fd, termios.TIOCSCTTY, 0)
for target in (0, 1, 2):
    os.dup2(fd, target)
if fd > 2:
    os.close(fd)
if cwd:
    os.chdir(cwd)
# A detached supervisor may ignore UI-exit signals. Restore normal terminal
# Ctrl-C behavior in the upstream client, which runs in its own TTY session.
signal.signal(signal.SIGINT, signal.SIG_DFL)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
os.write(ready_fd, b"1")
os.close(ready_fd)
os.execvpe(argv[0], argv, os.environ)
"""


@dataclass(frozen=True)
class TerminalEvent:
    kind: str  # output | exit
    text: str = ""
    returncode: int | None = None


class ProcessSession:
    """One process with a controlling TTY and nonblocking event retrieval.

    All methods except ``poll``/``alive`` are called from the UI thread. The
    reader thread only adds immutable events to ``_events``. Output retains
    ANSI sequences so a terminal renderer can preserve upstream formatting.
    """

    def __init__(self, argv: Sequence[str | os.PathLike], *, cwd: Path | None = None,
                 env: Mapping[str, str] | None = None, cols: int = 40, rows: int = 12):
        if not argv or not str(argv[0]):
            raise ValueError("A process executable is required")
        self.argv = tuple(str(part) for part in argv)
        if any("\x00" in part for part in self.argv):
            raise ValueError("NUL is not allowed in process arguments")
        self.cwd = Path(cwd) if cwd is not None else None
        self.env = dict(env or {})
        if cols < 1 or rows < 1:
            raise ValueError("Terminal dimensions must be positive")
        self.cols, self.rows = cols, rows
        self._events: Queue[TerminalEvent] = Queue()
        self._proc: subprocess.Popen | None = None
        self._master: int | None = None
        self._reader: Thread | None = None
        self._closed = False

    def start(self) -> "ProcessSession":
        if self._proc is not None:
            raise RuntimeError("Session already started")
        if os.name != "posix":
            raise OSError("Interactive PTY sessions require Linux")
        import fcntl
        import pty
        import select
        import termios

        master, slave = pty.openpty()
        ready_reader, ready_writer = os.pipe()
        try:
            # Keep the slave open here until the helper has opened its own
            # controlling TTY. Otherwise a fast master read gets EIO before
            # the child opens the slave, dropping all subsequent output.
            self._master = master
            size = struct.pack("HHHH", self.rows, self.cols, 0, 0)
            fcntl.ioctl(slave, termios.TIOCSWINSZ, size)
            payload = json.dumps((os.ttyname(slave), str(self.cwd) if self.cwd else "",
                                  self.argv, ready_writer))
            env = os.environ.copy()
            env.update(self.env)
            self._proc = subprocess.Popen(
                [sys.executable, "-c", _CHILD, payload],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                close_fds=True,
                pass_fds=(ready_writer,),
            )
            os.close(ready_writer)
            ready_writer = -1
            readable, _, _ = select.select([ready_reader], [], [], 10)
            if not readable:
                raise TimeoutError("PTY helper did not acquire its terminal")
            if os.read(ready_reader, 1) != b"1":
                raise RuntimeError("PTY helper exited before acquiring its terminal")
            self._reader = Thread(target=self._read, name="pm0-pty-reader", daemon=True)
            self._reader.start()
            return self
        except BaseException:
            self.close()
            raise
        finally:
            os.close(slave)
            os.close(ready_reader)
            if ready_writer >= 0:
                os.close(ready_writer)

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def send(self, text: str) -> None:
        if self._master is None or self._closed:
            raise RuntimeError("Session is not open")
        data = text.encode("utf-8")
        while data:
            written = os.write(self._master, data)
            data = data[written:]

    def send_line(self, line: str) -> None:
        if "\n" in line or "\r" in line or "\x00" in line:
            raise ValueError("Send one command line at a time")
        self.send(line + "\n")

    def interrupt(self) -> None:
        """Deliver a terminal Ctrl-C; the TTY sends SIGINT to its foreground group."""
        self.send("\x03")

    def resize(self, cols: int, rows: int) -> None:
        if cols < 1 or rows < 1:
            raise ValueError("Terminal dimensions must be positive")
        self.cols, self.rows = cols, rows
        if self._master is None:
            return
        import fcntl
        import termios

        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        if self._proc is not None and self.alive:
            self._signal_process(signal.SIGWINCH)

    def poll(self) -> list[TerminalEvent]:
        events: list[TerminalEvent] = []
        while True:
            try:
                events.append(self._events.get_nowait())
            except Empty:
                return events

    def wait(self, timeout: float | None = None) -> int | None:
        if self._proc is None:
            raise RuntimeError("Session was not started")
        try:
            code = self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        if self._reader is not None:
            self._reader.join(timeout=2)
        return code

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is not None and proc.poll() is None:
            self._signal_process(signal.SIGTERM)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._signal_process(signal.SIGKILL)
                proc.wait()
        if self._master is not None:
            os.close(self._master)
            self._master = None
        if self._reader is not None:
            self._reader.join(timeout=2)

    def _signal_process(self, sig: int) -> None:
        """Signal its session, or the launch helper before it calls setsid()."""
        proc = self._proc
        if proc is None or proc.poll() is not None:
            return
        try:
            if os.getpgid(proc.pid) == proc.pid:
                os.killpg(proc.pid, sig)
            else:
                proc.send_signal(sig)
        except ProcessLookupError:
            pass

    def _read(self) -> None:
        import codecs

        assert self._master is not None and self._proc is not None
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        while True:
            try:
                chunk = os.read(self._master, 65536)
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    break
                self._events.put(TerminalEvent("output", f"\n[PTY read error: {exc}]\n"))
                break
            if not chunk:
                break
            text = decoder.decode(chunk)
            if text:
                self._events.put(TerminalEvent("output", text))
        remainder = decoder.decode(b"", final=True)
        if remainder:
            self._events.put(TerminalEvent("output", remainder))
        code = self._proc.wait()
        self._events.put(TerminalEvent("exit", returncode=code))


class TerminalSession(ProcessSession):
    """A process session running the direct upstream client executable."""

    @classmethod
    def for_client(cls, client: Path, port: str | None, *, cwd: Path,
                   env: Mapping[str, str] | None = None,
                   cols: int = 40, rows: int = 12) -> "TerminalSession":
        from .backend import validate_endpoint

        client = Path(client)
        if not client.is_file():
            raise FileNotFoundError(client)
        argv = [str(client)]
        if port is not None:
            argv.extend(("-p", validate_endpoint(port)))
        argv.append("-f")
        return cls(argv, cwd=cwd, env=env,
                   cols=cols, rows=rows)


class TerminalScreen:
    """Small incremental VT screen for the Cardputer framebuffer.

    It handles cursor movement and erasure used by readline and upstream
    progress output. Unknown control sequences are ignored rather than shown
    as garbage. The raw PTY stream remains available for full logs.
    """

    def __init__(self, cols: int = 40, rows: int = 12, history: int = 1000):
        if cols < 1 or rows < 1:
            raise ValueError("Terminal dimensions must be positive")
        self.cols, self.rows = cols, rows
        self.cells = [[" "] * cols for _ in range(rows)]
        self.row = self.col = 0
        self.history: deque[str] = deque(maxlen=history)
        self.scroll_count = 0
        self._state = "text"
        self._params = ""

    def feed(self, text: str) -> None:
        for char in text:
            if self._state == "esc":
                if char == "[":
                    self._state, self._params = "csi", ""
                elif char == "]":
                    self._state = "osc"
                else:
                    self._state = "text"
                continue
            if self._state == "osc":
                if char == "\x07":
                    self._state = "text"
                elif char == "\x1b":
                    self._state = "osc_esc"
                continue
            if self._state == "osc_esc":
                self._state = "text" if char == "\\" else "osc"
                continue
            if self._state == "csi":
                if "@" <= char <= "~":
                    self._csi(char)
                    self._state = "text"
                elif len(self._params) < 64:
                    self._params += char
                else:
                    self._state = "text"
                continue
            if char == "\x1b":
                self._state = "esc"
            elif char == "\r":
                self.col = 0
            elif char == "\n":
                self._newline()
            elif char == "\b":
                self.col = max(0, self.col - 1)
            elif char == "\t":
                self.col = min(self.cols - 1, ((self.col // 8) + 1) * 8)
            elif char >= " ":
                if self.col >= self.cols:
                    self._newline()
                    self.col = 0
                self.cells[self.row][self.col] = char
                self.col += 1

    def lines(self) -> list[str]:
        return ["".join(line).rstrip() for line in self.cells]

    def all_lines(self) -> list[str]:
        return list(self.history) + self.lines()

    def _newline(self) -> None:
        self.col = 0
        if self.row == self.rows - 1:
            self.history.append("".join(self.cells[0]).rstrip())
            self.scroll_count += 1
            self.cells.pop(0)
            self.cells.append([" "] * self.cols)
        else:
            self.row += 1

    def _csi(self, code: str) -> None:
        raw = self._params.lstrip("?")
        try:
            args = [int(part) if part else 0 for part in raw.split(";")]
        except ValueError:
            return
        first = args[0] if args else 0
        n = first or 1
        if code == "A":
            self.row = max(0, self.row - n)
        elif code == "B":
            self.row = min(self.rows - 1, self.row + n)
        elif code == "C":
            self.col = min(self.cols - 1, self.col + n)
        elif code == "D":
            self.col = max(0, self.col - n)
        elif code in ("H", "f"):
            self.row = max(0, min(self.rows - 1, (first or 1) - 1))
            self.col = max(0, min(self.cols - 1, ((args[1] if len(args) > 1 else 1) or 1) - 1))
        elif code == "G":
            self.col = max(0, min(self.cols - 1, n - 1))
        elif code == "K":
            start, stop = (0, self.cols) if first == 2 else (0, min(self.col + 1, self.cols)) if first == 1 else (min(self.col, self.cols), self.cols)
            self.cells[self.row][start:stop] = [" "] * (stop - start)
        elif code == "J":
            if first == 2:
                self.cells = [[" "] * self.cols for _ in range(self.rows)]
                self.row = self.col = 0
            elif first == 0:
                self.cells[self.row][self.col:] = [" "] * (self.cols - self.col)
                for index in range(self.row + 1, self.rows):
                    self.cells[index] = [" "] * self.cols
        # m (SGR), cursor visibility, bracketed paste, etc. do not change text.
