# SPDX-License-Identifier: AGPL-3.0-only
"""A minimal clamd client (INSTREAM over TCP or a unix socket), stdlib only.

Written here instead of using the `clamd` PyPI package (unmaintained, one more dependency for ~60 lines).
FAILS CLOSED: only the exact reply `stream: OK` is "clean". An error, a size-limit reply, a timeout, an
unreachable daemon, a garbled answer: all of them are `error`, and an attachment with an `error` is not delivered.
"""
from __future__ import annotations

import re
import socket
import struct
from dataclasses import dataclass
from typing import Callable, Optional

CHUNK = 64 * 1024
_FOUND = re.compile(r"^stream: (.{1,120}) FOUND$")


@dataclass(frozen=True)
class AvResult:
    status: str            # "clean" | "infected" | "error"
    signature: str = ""
    detail: str = ""


class Clamd:
    def __init__(self, address: str, timeout: float = 30.0, connect: Optional[Callable[[], socket.socket]] = None):
        """address: `tcp://host:3310` or `unix:///path/to.sock`."""
        self.address = address
        self.timeout = timeout
        self._connect = connect or self._default_connect

    def _default_connect(self) -> socket.socket:
        if self.address.startswith("unix://"):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(self.timeout)
            s.connect(self.address[len("unix://"):])
            return s
        m = re.match(r"^tcp://([^:/]+):(\d{1,5})$", self.address)
        if not m:
            raise ValueError("bad clamd address")
        return socket.create_connection((m.group(1), int(m.group(2))), timeout=self.timeout)

    def _command(self, cmd: bytes, payload: Optional[bytes] = None) -> str:
        s = self._connect()
        try:
            s.settimeout(self.timeout)
            s.sendall(b"z" + cmd + b"\0")
            if payload is not None:
                for i in range(0, len(payload), CHUNK):
                    chunk = payload[i:i + CHUNK]
                    s.sendall(struct.pack("!I", len(chunk)) + chunk)
                s.sendall(struct.pack("!I", 0))
            buf = b""
            while len(buf) < 4096:
                part = s.recv(4096)
                if not part:
                    break
                buf += part
                if b"\0" in buf:
                    break
            return buf.split(b"\0", 1)[0].decode("utf-8", "replace").strip()
        finally:
            try:
                s.close()
            except OSError:
                pass

    def ping(self) -> bool:
        try:
            return self._command(b"PING") == "PONG"
        except (OSError, ValueError):
            return False

    def scan(self, data: bytes) -> AvResult:
        try:
            reply = self._command(b"INSTREAM", data)
        except (OSError, ValueError, struct.error) as e:
            return AvResult("error", detail=type(e).__name__)
        if reply == "stream: OK":
            return AvResult("clean")
        m = _FOUND.match(reply)
        if m:
            return AvResult("infected", signature=re.sub(r"[^A-Za-z0-9._:/+-]", "_", m.group(1))[:80])
        return AvResult("error", detail=re.sub(r"[^A-Za-z0-9 ._:-]", "_", reply)[:60] or "empty reply")
