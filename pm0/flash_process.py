"""Detached, owner-only PTY supervisor for a guided firmware image write.

The upstream flasher must keep its controlling TTY even if APPLaunch closes the
PM0 UI. The supervisor owns that TTY, records every output/exit event, and
accepts only the exact upstream continuation prompt through a local socket.
Closing a facade disconnects the UI; it never signals the flasher.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import time
from typing import Mapping, Sequence
from uuid import uuid4

from .terminal import ProcessSession, TerminalEvent


_PROMPT = "Press ENTER to continue or CTRL-C to cancel..."
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_MAX_MESSAGE = 4096


def _state_root() -> Path:
    return Path.home() / ".local" / "state" / "pm0" / "flash"


def _secure_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise PermissionError(f"Flash supervisor directory must be owner-only: {path}")


def _write_private(path: Path, payload: bytes) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())


def _atomic_json(path: Path, value: dict) -> None:
    temporary = path.with_name("." + path.name + "." + uuid4().hex)
    _write_private(temporary, (json.dumps(value, sort_keys=True) + "\n").encode("utf-8"))
    os.replace(temporary, path)


def _read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _control(path: Path, request: dict, *, timeout: float = 1.0) -> dict:
    message = (json.dumps(request, separators=(",", ":")) + "\n").encode("utf-8")
    if len(message) > _MAX_MESSAGE:
        raise ValueError("Flash supervisor request is too long")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        connection.connect(str(path / "ctl"))
        connection.sendall(message)
        reply = bytearray()
        while not reply.endswith(b"\n") and len(reply) <= _MAX_MESSAGE:
            chunk = connection.recv(_MAX_MESSAGE - len(reply))
            if not chunk:
                break
            reply.extend(chunk)
    if not reply.endswith(b"\n"):
        raise RuntimeError("Flash supervisor did not answer")
    value = json.loads(reply)
    if not isinstance(value, dict):
        raise RuntimeError("Invalid flash supervisor reply")
    return value


def active_flash_workers(state_root: Path | None = None) -> tuple[Path, ...]:
    """Return workers confirmed live by their local control socket."""
    if os.name != "posix":
        return ()
    root = Path(state_root) if state_root is not None else _state_root()
    if not root.is_dir() or root.is_symlink():
        return ()
    active = []
    for path in root.iterdir():
        if not path.is_dir() or path.is_symlink():
            continue
        status = _read_json(path / "status.json")
        if not status or status.get("state") not in {"starting", "guarding", "running"}:
            continue
        try:
            reply = _control(path, {"op": "status"}, timeout=0.2)
        except (OSError, ValueError, RuntimeError):
            # A guard probe can legitimately take longer than the UI startup
            # wait. Verify the worker PID during that interval; a starting
            # reservation covers only the tiny spawn-to-first-status gap.
            pid = status.get("pid")
            if isinstance(pid, int) and pid > 0:
                try:
                    command = (Path("/proc") / str(pid) / "cmdline").read_bytes()
                    running = str(path).encode() in command and b"pm0.flash_process" in command
                except OSError:
                    running = False
            else:
                running = (status.get("state") == "starting" and
                           time.time() - float(status.get("at", 0)) < 120)
            if running:
                active.append(path)
            continue
        if reply.get("ok") is True and reply.get("job_id") == path.name:
            active.append(path)
    return tuple(active)


class DetachedFlashSession:
    """ProcessSession-shaped facade; the flash PTY lives in another process."""

    def __init__(self, argv: Sequence[str | os.PathLike], *, cwd: Path | None = None,
                 env: Mapping[str, str] | None = None, cols: int = 40, rows: int = 12,
                 state_root: Path | None = None, verify_bundle: bool = True):
        if not argv or not str(argv[0]) or any("\x00" in str(part) for part in argv):
            raise ValueError("A valid flash executable is required")
        if cwd is None:
            raise ValueError("A verified bundle directory is required")
        self.argv = tuple(str(part) for part in argv)
        self.cwd = Path(cwd)
        self.env = dict(env or {})
        self.cols, self.rows = cols, rows
        self.state_root = Path(state_root) if state_root is not None else _state_root()
        self.verify_bundle = verify_bundle
        self.guard: dict = {}
        self.path: Path | None = None
        self._proc: subprocess.Popen | None = None
        self._offset = 0
        self._saw_exit = False
        self._death_observed_at: float | None = None
        self._closed = False

    def configure_guard(self, *, source_sha: str, manifest_sha256: str,
                        model: str, mode: str, probe_kind: str, port: str,
                        usb_serial: str | None, usb_generation: str | None,
                        bootloader_mode: bool,
                        processor_uid: str | None = None,
                        legacy_capacity: dict | None = None) -> None:
        if self.path is not None:
            raise RuntimeError("Flash guard must be set before starting")
        self.guard = {
            "source_sha": source_sha,
            "manifest_sha256": manifest_sha256,
            "model": model,
            "mode": mode,
            "probe_kind": probe_kind,
            "port": port,
            "usb_serial": usb_serial,
            "usb_generation": usb_generation,
            "processor_uid": processor_uid,
            "bootloader_mode": bootloader_mode,
            "legacy_capacity": legacy_capacity,
        }

    def start(self) -> "DetachedFlashSession":
        import fcntl

        if os.name != "posix":
            raise OSError("Detached flash sessions require Linux")
        if self.path is not None:
            raise RuntimeError("Flash session already started")
        if self.verify_bundle and not self.guard:
            raise RuntimeError("Verified bundle and device guard are required")
        _secure_directory(self.state_root)
        lock = os.open(self.state_root / "launch.lock",
                       os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return self._start_locked()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)

    def _start_locked(self) -> "DetachedFlashSession":
        active = active_flash_workers(self.state_root)
        if active:
            raise RuntimeError(f"Another flash supervisor is active: {active[0]}")
        path = self.state_root / (time.strftime("%y%m%d%H%M%S") + "-" + uuid4().hex[:12])
        if len(os.fsencode(path / "ctl")) > 100:
            raise OSError("Flash supervisor state path is too long for a Unix socket")
        _secure_directory(path)
        self.path = path
        spec = {
            "job_id": path.name, "argv": self.argv, "cwd": str(self.cwd),
            "env": self.env, "cols": self.cols, "rows": self.rows,
            "verify_bundle": self.verify_bundle, "guard": self.guard,
        }
        _write_private(path / "spec.json", (json.dumps(spec, sort_keys=True) + "\n").encode("utf-8"))
        _write_private(path / "events.jsonl", b"")
        _atomic_json(path / "status.json", {"state": "starting", "at": time.time(),
                                            "job_id": path.name})
        self._proc = subprocess.Popen(
            [sys.executable, "-m", "pm0.flash_process", "--worker", str(path)],
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
        )
        # Return once the detached worker owns its socket. Bundle/device
        # checks continue there, so the UI can display progress without a
        # long synchronous wait or an ambiguous startup timeout.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = _read_json(path / "status.json") or {}
            if status.get("state") in {"guarding", "running"}:
                return self
            if status.get("state") == "finished":
                raise RuntimeError(f"Flash supervisor could not start; inspect {path / 'events.jsonl'}")
            if self._proc.poll() is not None:
                _atomic_json(path / "status.json", {"state": "finished", "at": time.time(),
                                                    "job_id": path.name,
                                                    "returncode": self._proc.returncode})
                raise RuntimeError(f"Flash supervisor could not start; inspect {path / 'events.jsonl'}")
            time.sleep(0.05)
        if self._proc.poll() is None:
            return self  # Keep observing a slow but live supervisor.
        _atomic_json(path / "status.json", {"state": "finished", "at": time.time(),
                                            "job_id": path.name,
                                            "returncode": self._proc.returncode})
        raise RuntimeError(f"Flash supervisor could not start; inspect {path / 'events.jsonl'}")

    @property
    def alive(self) -> bool:
        if self.path is None:
            return False
        status = _read_json(self.path / "status.json") or {}
        if status.get("state") == "finished":
            return False
        return self._proc is not None and self._proc.poll() is None

    def poll(self) -> list[TerminalEvent]:
        if self.path is None or self._closed:
            return []
        events = []
        try:
            with (self.path / "events.jsonl").open("rb") as source:
                source.seek(self._offset)
                while True:
                    line_start = source.tell()
                    line = source.readline()
                    if not line:
                        break
                    if not line.endswith(b"\n"):
                        source.seek(line_start)
                        break
                    value = json.loads(line)
                    if value.get("kind") not in {"output", "exit"}:
                        raise ValueError("Invalid flash supervisor event")
                    item = TerminalEvent(value["kind"], value.get("text", ""), value.get("returncode"))
                    events.append(item)
                    self._offset = source.tell()
                    self._saw_exit = self._saw_exit or item.kind == "exit"
        except (OSError, ValueError) as exc:
            events.append(TerminalEvent("output", f"\n[PM0 flash log read error: {exc}]\n"))
        if not self._saw_exit and self._proc is not None and self._proc.poll() is not None:
            if self._death_observed_at is None:
                self._death_observed_at = time.monotonic()
            elif time.monotonic() - self._death_observed_at > 0.5:
                self._saw_exit = True
                events.append(TerminalEvent("output", "\n[PM0 flash supervisor stopped unexpectedly; inspect the device]\n"))
                events.append(TerminalEvent("exit", returncode=255))
        return events

    def send(self, text: str) -> None:
        if text != "\n" or self.path is None or self._closed:
            raise RuntimeError("Only the observed flash continuation prompt may be answered")
        reply = _control(self.path, {"op": "enter"})
        if reply.get("ok") is not True:
            raise RuntimeError(reply.get("error", "Flash supervisor rejected input"))

    def interrupt(self) -> None:
        if self.path is None or self._closed:
            raise RuntimeError("Flash supervisor is not connected")
        reply = _control(self.path, {"op": "interrupt"})
        if reply.get("ok") is not True:
            raise RuntimeError(reply.get("error", "Cannot interrupt a running flash"))

    def close(self) -> None:
        """Detach from the UI. The supervisor and active image write continue."""
        self._closed = True
        if self._proc is not None:
            self._proc.poll()  # Reap an already-finished child without signaling it.


def _append_event(path: Path, item: TerminalEvent) -> None:
    value = {"kind": item.kind, "text": item.text, "returncode": item.returncode}
    with (path / "events.jsonl").open("ab", buffering=0) as output:
        output.write((json.dumps(value, ensure_ascii=False) + "\n").encode("utf-8"))
        os.fsync(output.fileno())


def _verify_guard(spec: dict) -> None:
    if not spec.get("verify_bundle"):
        return
    from .flash import probe_bootloader, probe_bootloader_capacity, probe_bwm_status, probe_device
    from .updater import MANIFEST, load_manifest

    guard = spec["guard"]
    root = Path(spec["cwd"])
    manifest = root / MANIFEST
    if hashlib.sha256(manifest.read_bytes()).hexdigest() != guard["manifest_sha256"]:
        raise RuntimeError("Flash bundle manifest changed before supervisor start")
    bundle = load_manifest(root, verify_files=True, expected_sha=guard["source_sha"])
    if Path(spec["argv"][0]).resolve() != bundle.client.resolve():
        raise RuntimeError("Flash executable changed before supervisor start")
    argv = spec["argv"]
    if "--port" not in argv or argv[argv.index("--port") + 1] != guard["port"]:
        raise RuntimeError("Flash endpoint changed before supervisor start")
    if guard["bootloader_mode"]:
        bootloader = probe_bootloader(guard["port"])
        if (bootloader.usb_generation != guard["usb_generation"] or
                (guard.get("usb_serial") and bootloader.serial != guard["usb_serial"])):
            raise RuntimeError("Flash device USB identity changed before supervisor start")
        if bootloader.model_hint == "PM5" and guard["model"] != "pm5":
            raise RuntimeError("Flash device family changed before supervisor start")
        if bootloader.model_hint == "PM3RDV4" and guard["model"] != "rdv4":
            raise RuntimeError("Flash device family changed before supervisor start")
        if guard.get("legacy_capacity"):
            capacity = probe_bootloader_capacity(bundle.client, guard["port"])
            expected = guard["legacy_capacity"]
            if any(getattr(capacity, field) != expected[field] for field in expected):
                raise RuntimeError("RDV4 bootloader capacity changed before supervisor start")
            after = probe_bootloader(guard["port"])
            if (after.serial != bootloader.serial or
                    after.usb_generation != bootloader.usb_generation):
                raise RuntimeError("RDV4 USB identity changed during supervisor proof")
    else:
        fresh = probe_device(bundle.client, guard["port"])
        if fresh.model != guard["model"] or fresh.probe_kind != guard["probe_kind"]:
            raise RuntimeError("Flash device model or protocol changed before supervisor start")
        if (guard["model"] == "pm5" and guard["port"].startswith(("ble:", "tcp:", "udp:"))
                and (not guard.get("processor_uid")
                     or fresh.processor_uid != guard["processor_uid"])):
            raise RuntimeError("PM5 Processor Unique ID changed or is missing before wireless write")
        if (guard.get("usb_serial") and fresh.usb_serial != guard["usb_serial"] or
                guard.get("usb_generation") and fresh.usb_generation != guard["usb_generation"]):
            raise RuntimeError("Flash device USB identity changed before supervisor start")
        if guard["mode"] == "bwm":
            status = probe_bwm_status(bundle.client, guard["port"])
            if status.charge_percent < 50:
                raise RuntimeError("Charge the PM5 battery to at least 50% before upgrading the BWM")


def _handle_control(connection: socket.socket, *, job_id: str, session: ProcessSession,
                    recent: str, prompt_answered: bool) -> bool:
    connection.settimeout(1)
    request = bytearray()
    try:
        while not request.endswith(b"\n") and len(request) <= _MAX_MESSAGE:
            part = connection.recv(_MAX_MESSAGE - len(request))
            if not part:
                break
            request.extend(part)
        value = json.loads(request) if request.endswith(b"\n") else {}
        operation = value.get("op") if isinstance(value, dict) else None
        if operation == "status":
            reply = {"ok": True, "job_id": job_id}
        elif operation in {"enter", "interrupt"}:
            if prompt_answered or _PROMPT not in _ANSI.sub("", recent):
                reply = {"ok": False, "error": "No unanswered upstream confirmation prompt"}
            else:
                session.send("\n" if operation == "enter" else "\x03")
                reply = {"ok": True, "job_id": job_id}
                prompt_answered = True
        else:
            reply = {"ok": False, "error": "Unsupported flash supervisor request"}
    except (OSError, ValueError, RuntimeError) as exc:
        reply = {"ok": False, "error": str(exc)}
    try:
        connection.sendall((json.dumps(reply) + "\n").encode("utf-8"))
    except OSError:
        pass
    return prompt_answered


def _run_worker(path: Path) -> int:
    spec = _read_json(path / "spec.json")
    if not spec or spec.get("job_id") != path.name:
        return 127
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    session: ProcessSession | None = None
    result_code = 127
    recent = ""
    prompt_answered = False
    try:
        listener.bind(str(path / "ctl"))
        os.chmod(path / "ctl", 0o600)
        listener.listen(4)
        _atomic_json(path / "status.json", {"state": "guarding", "at": time.time(),
                                            "job_id": path.name, "pid": os.getpid()})
        _append_event(path, TerminalEvent("output", "[PM0] Checking bundle and live device before write...\n"))
        _verify_guard(spec)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        session = ProcessSession(spec["argv"], cwd=Path(spec["cwd"]),
                                 env=spec["env"], cols=spec["cols"], rows=spec["rows"])
        session.start()
        # A normal APPLaunch/UI exit must not interrupt an active image write.
        _atomic_json(path / "status.json", {"state": "running", "at": time.time(),
                                            "job_id": path.name, "pid": os.getpid()})
        while True:
            for event in session.poll():
                _append_event(path, event)
                if event.kind == "output":
                    recent = (recent + event.text)[-4096:]
                elif event.kind == "exit":
                    result_code = event.returncode if event.returncode is not None else 127
                    return result_code
            readable, _, _ = select.select([listener], [], [], 0.05)
            if readable:
                connection, _ = listener.accept()
                with connection:
                    prompt_answered = _handle_control(
                        connection, job_id=path.name, session=session,
                        recent=recent, prompt_answered=prompt_answered)
    except BaseException as exc:
        try:
            _append_event(path, TerminalEvent("output", f"\n[PM0 flash supervisor error: {exc}]\n"))
        except OSError:
            pass
        if session is not None and session.alive:
            # Preserve the PTY and flasher even if supervision/logging fails.
            while session.alive:
                for item in session.poll():
                    if item.kind == "output":
                        recent = (recent + item.text)[-4096:]
                    try:
                        _append_event(path, item)
                    except OSError:
                        pass
                try:
                    readable, _, _ = select.select([listener], [], [], 0.1)
                    if readable:
                        connection, _ = listener.accept()
                        with connection:
                            prompt_answered = _handle_control(
                                connection, job_id=path.name, session=session,
                                recent=recent, prompt_answered=prompt_answered)
                except (OSError, ValueError):
                    time.sleep(0.1)
        else:
            try:
                _append_event(path, TerminalEvent("exit", returncode=127))
            except OSError:
                pass
        return 127
    finally:
        if session is not None:
            if session.alive:
                while session.alive:
                    session.poll()
                    time.sleep(0.1)
            session.close()
        listener.close()
        try:
            (path / "ctl").unlink(missing_ok=True)
        except OSError:
            pass
        _atomic_json(path / "status.json", {"state": "finished", "at": time.time(),
                                            "job_id": path.name, "returncode": result_code})


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", type=Path, required=True)
    args = parser.parse_args()
    path = args.worker
    if (path.is_symlink() or path.parent.is_symlink() or
            path.lstat().st_uid != os.getuid() or
            stat.S_IMODE(path.lstat().st_mode) != 0o700):
        raise PermissionError("Flash supervisor job directory is not owner-only")
    return _run_worker(path)


if __name__ == "__main__":
    raise SystemExit(main())
