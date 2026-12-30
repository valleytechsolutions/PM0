"""Optional, loopback-only PM5 BWM BLE bridge from the pinned upstream bundle.

The native client can connect to ``ble:MAC`` directly. This supervisor offers
the upstream Bleak bridge as a fallback when that transport fails on a device.
It never binds a network interface other than 127.0.0.1.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from typing import Callable

from .backend import Connection, validate_endpoint


class BwmBridge:
    def __init__(self, client: Path | str, address: str,
                 *, spawn: Callable = subprocess.Popen):
        endpoint = validate_endpoint("ble:" + address)
        self.address = endpoint[4:]
        self.client = Path(client)
        self.script = self.client.parent / "pm5_ble_bridge.py"
        self.spawn = spawn
        self.process = None
        self.port: int | None = None
        self._ready = threading.Event()
        self._disconnected = threading.Event()
        self._unsafe_listener = threading.Event()
        self._stopping = threading.Event()
        self._eof = threading.Event()
        self._output = ""

    @property
    def connection(self) -> Connection:
        if self.port is None:
            raise RuntimeError("BWM bridge has no local port yet")
        return Connection(f"BWM bridge {self.address}",
                          f"tcp:127.0.0.1:{self.port}", "bridge")

    @property
    def alive(self) -> bool:
        return (self._ready.is_set() and not self._disconnected.is_set()
                and not self._unsafe_listener.is_set()
                and not self._stopping.is_set() and self.process is not None
                and self.process.poll() is None)

    @property
    def ready(self) -> bool:
        return self._ready.is_set()

    @property
    def output(self) -> str:
        return self._output

    def _read_output(self) -> None:
        stream = self.process.stdout
        if stream is None:
            self._eof.set()
            return
        try:
            for line in stream:
                self._output = (self._output + line)[-2000:]
                if "TCP listening on" in line:
                    match = re.fullmatch(r"\[bridge\] TCP listening on \('127\.0\.0\.1', (\d+)\)", line.strip())
                    if match and int(match.group(1)) == self.port:
                        self._ready.set()
                    else:
                        self._unsafe_listener.set()
                # The pinned bridge can abandon its BLE writer task on a GATT
                # write error while its TCP listener and process remain alive.
                # Stop offering that dead link as a working connection.
                if ("device disconnected" in line.lower()
                        or "ble write error:" in line.lower()):
                    self._disconnected.set()
        finally:
            self._eof.set()

    def start(self, timeout: float = 30) -> Connection:
        """Wait for upstream BLE connection and the local TCP listener."""
        if not 1 <= timeout <= 120:
            raise ValueError("Bridge start timeout must be 1–120 seconds")
        if self.process is not None:
            raise RuntimeError("BWM bridge has already been started")
        if self.client.parent.name != "client" or not self.client.is_file() or not self.script.is_file():
            raise FileNotFoundError("The selected upstream client has no matching PM5 BLE bridge script")
        from .updater import active_bundle

        bundle = active_bundle()
        if bundle is None or bundle.client.resolve() != self.client.resolve():
            raise RuntimeError("BWM bridge requires the selected client from an active PM0 bundle")
        for relative, path in (("client/proxmark3", self.client),
                               ("client/pm5_ble_bridge.py", self.script)):
            expected = bundle.manifest["files"].get(relative)
            if expected is None or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                raise RuntimeError(f"Pinned BWM bridge source failed SHA-256 verification: {relative}")

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as reserved:
            reserved.bind(("127.0.0.1", 0))
            self.port = reserved.getsockname()[1]
        argv = [sys.executable, "-u", str(self.script), "--address", self.address,
                "--tcp", f"127.0.0.1:{self.port}"]
        self.process = self.spawn(argv, cwd=str(self.client.parent.parent),
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True,
                                  encoding="utf-8", errors="replace",
                                  start_new_session=(os.name == "posix"))
        threading.Thread(target=self._read_output, daemon=True).start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not self._stopping.is_set():
            if self._ready.wait(0.1):
                if self.alive:
                    return self.connection
                break
            if (self.process.poll() is not None or self._disconnected.is_set()
                    or self._unsafe_listener.is_set() or self._eof.is_set()):
                break
        detail = self._output.strip().splitlines()[-1:] or ["No bridge status was reported"]
        self.stop()
        raise RuntimeError(f"BWM BLE bridge did not become ready: {detail[0]}")

    def stop(self) -> None:
        self._stopping.set()
        process = self.process
        if process is None:
            return
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
