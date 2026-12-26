# SPDX-License-Identifier: MPL-2.0
"""A minimal clamd client (INSTREAM over TCP or a unix socket), stdlib only.

Written here instead of using the `clamd` PyPI package (unmaintained, one more dependency for ~60 lines).
FAILS CLOSED: only the exact reply `stream: OK` is "clean". An error, a size-limit reply, a timeout, an
unreachable daemon, a garbled answer: all of them are `error`, and an attachment with an `error` is not delivered.
"""
from __future__ import annotations

import re
import socket
import struct
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from .body import CHUNK, Body

_FOUND = re.compile(r"^stream: (.{1,120}) FOUND$")
# clamd's own words when a limit of ITS configuration stopped the scan (StreamMaxLength), and the pseudo-signature it
# reports with `AlertExceedsMax yes` when MaxFileSize / MaxScanSize / MaxScanTime / MaxRecursion cut the scan short.
# Neither is malware and neither is a clean file: the file was NOT fully scanned (see `AvResult.limit`).
_SIZE_LIMIT = "size limit exceeded"
_LIMITS_SIGNATURE = "Heuristics.Limits.Exceeded"
# Time allowed per byte on top of `total_timeout` (scanner speed assumed at least this): 2 GiB then gets +17 min.
DEFAULT_RATE = 2 * 1024 * 1024


@dataclass(frozen=True)
class AvResult:
    status: str            # "clean" | "infected" | "error"
    signature: str = ""
    detail: str = ""
    limit: bool = False    # status "error" because the scanner's own size/time limits stopped it: NOT scanned, not malware


class Clamd:
    def __init__(self, address: str, timeout: float = 30.0, connect: Optional[Callable[[], socket.socket]] = None,
                 total_timeout: Optional[float] = None, rate: int = DEFAULT_RATE):
        """address: `tcp://host:3310` or `unix:///path/to.sock`. `timeout`: each socket operation;
        `total_timeout`: the whole scan, connection to verdict (default 4x `timeout`).
        `rate` (bytes/s): a scan of N bytes gets `N / rate` seconds more, both for the whole scan and for the wait
        for the verdict (clamd scans after the last byte arrived, so a big file keeps the socket silent for a while)."""
        self.address = address
        self.timeout = timeout
        self.total_timeout = total_timeout if total_timeout is not None else 4 * timeout
        self.rate = max(1, int(rate))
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

    def _command(self, cmd: bytes, chunks: Optional[Iterable[bytes]] = None, extra: float = 0.0) -> str:
        """Send one command (and, for INSTREAM, the stream) and return the reply.

        The body is sent `CHUNK` bytes at a time straight from `chunks` (memory or a spool file): nothing is
        joined or copied whole. `timeout` bounds every socket operation; `total_timeout` bounds the whole exchange
        (a clamd that keeps accepting a few bytes at a time cannot hold the request for ever). `extra` seconds are
        added to the whole-scan budget and to the wait for the verdict (big files, see `rate`)."""
        deadline = time.monotonic() + self.total_timeout + extra
        s = self._connect()

        def left() -> float:
            r = deadline - time.monotonic()
            if r <= 0:
                raise TimeoutError("clamd total timeout")
            return min(self.timeout, r)

        try:
            s.settimeout(left())
            s.sendall(b"z" + cmd + b"\0")
            if chunks is not None:
                try:
                    for piece in chunks:
                        for i in range(0, len(piece), CHUNK):        # never more than CHUNK per INSTREAM frame
                            part = piece[i:i + CHUNK]
                            s.settimeout(left())
                            s.sendall(struct.pack("!I", len(part)))
                            s.sendall(part)
                    s.settimeout(left())
                    s.sendall(struct.pack("!I", 0))
                except (BrokenPipeError, ConnectionResetError):
                    # clamd closes the stream as soon as it refuses it (StreamMaxLength: "INSTREAM size limit
                    # exceeded"). Read what it said, if anything, so the audit says why; the verdict is `error`.
                    reply = self._read_reply(s, min(self.timeout, 2.0))
                    raise _Interrupted(reply or "stream interrupted")
            s.settimeout(min(self.timeout + extra, max(0.001, deadline - time.monotonic())))
            return self._read_reply(s, None)
        finally:
            try:
                s.close()
            except OSError:
                pass

    @staticmethod
    def _read_reply(s: socket.socket, timeout: Optional[float]) -> str:
        buf = b""
        try:
            if timeout is not None:
                s.settimeout(timeout)
            while len(buf) < 4096:
                part = s.recv(4096)
                if not part:
                    break
                buf += part
                if b"\0" in buf:
                    break
        except OSError:
            if timeout is None:
                raise
        return buf.split(b"\0", 1)[0].decode("utf-8", "replace").strip()

    def ping(self) -> bool:
        try:
            return self._command(b"PING") == "PONG"
        except (OSError, ValueError):
            return False

    def scan(self, data: "bytes | Body") -> AvResult:
        """`data`: bytes, or a `Body` (streamed from its spool file, never loaded whole)."""
        body = data if isinstance(data, Body) else Body.from_bytes(data)
        try:
            reply = self._command(b"INSTREAM", body.chunks(), extra=body.size / self.rate)
        except _Interrupted as e:
            return AvResult("error", detail=_clean_detail(str(e)), limit=_SIZE_LIMIT in str(e).lower())
        except (OSError, ValueError, struct.error) as e:
            return AvResult("error", detail=type(e).__name__)
        if reply == "stream: OK":
            return AvResult("clean")
        m = _FOUND.match(reply)
        if m and m.group(1).startswith(_LIMITS_SIGNATURE):
            return AvResult("error", detail="scan limits exceeded", limit=True)
        if m:
            return AvResult("infected", signature=re.sub(r"[^A-Za-z0-9._:/+-]", "_", m.group(1))[:80])
        return AvResult("error", detail=_clean_detail(reply), limit=_SIZE_LIMIT in reply.lower())

    # `Pipeline` passes a `Body` only to an antivirus that says it can stream one (test doubles get bytes).
    scan_body = scan


class _Interrupted(Exception):
    """clamd closed the connection while the stream was still being sent."""


def _clean_detail(reply: str) -> str:
    return re.sub(r"[^A-Za-z0-9 ._:-]", "_", reply)[:60] or "empty reply"
