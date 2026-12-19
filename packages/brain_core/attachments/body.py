# SPDX-License-Identifier: MPL-2.0
"""The bytes of ONE attachment, held either in memory or in a spool file on the state volume.

The gate receives up to `Limits.share_max_bytes` (100 MiB by default) per request and several requests at once.
Holding each body in RAM (and briefly twice, while joining the received chunks) is what made the gate's peak
grow with the file size. `Spool` writes the body to disk as it arrives, hashing it on the way; the pipeline then
reads it back in `CHUNK` pieces (antivirus, sandbox stdin) and looks at no more than `HEAD` bytes for the type
checks, so the memory a request needs no longer depends on the size of the file.

`Body.from_bytes` wraps bytes already in memory (tests, small callers) behind the same interface.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from typing import BinaryIO, Iterator, Optional

CHUNK = 64 * 1024
# Enough for every content check in `policy` (the deepest one looks at offset 0x8001..0x8006, ISO 9660).
HEAD = 64 * 1024
SPOOL_DIR = "incoming"


class Body:
    def __init__(self, size: int, sha256: str, head: bytes, *, data: Optional[bytes] = None,
                 fileobj: Optional[BinaryIO] = None, path: str = ""):
        self.size, self.sha256, self.head = size, sha256, head
        self._data, self._f, self.path = data, fileobj, path

    @classmethod
    def from_bytes(cls, data: bytes) -> "Body":
        return cls(len(data), hashlib.sha256(data).hexdigest(), bytes(data[:HEAD]), data=data)

    @property
    def in_memory(self) -> bool:
        return self._data is not None

    def chunks(self, size: int = CHUNK) -> Iterator[bytes]:
        """The whole body, `size` bytes at a time, from the start (each call starts over)."""
        if self._data is not None:
            mv = memoryview(self._data)
            for i in range(0, len(mv), size):
                yield mv[i:i + size]
            return
        self._f.seek(0)
        while True:
            b = self._f.read(size)
            if not b:
                return
            yield b

    def read_all(self) -> bytes:
        """The whole body as bytes. Only for consumers that need it whole and whose size is already bounded."""
        if self._data is not None:
            return self._data
        self._f.seek(0)
        return self._f.read()

    def close(self) -> None:
        if self._f is not None:
            try:
                self._f.close()
            except OSError:
                pass


class Spool:
    """Write-once spool file under `<state>/incoming/`, mode 0600, removed by `discard()` (always call it).

    The file is opened read+write and kept open: the pipeline reads the body back through THIS descriptor, so a
    retention purge of the quarantine copy cannot pull the bytes away mid-scan."""

    def __init__(self, state_dir: str):
        d = os.path.join(state_dir, SPOOL_DIR)
        os.makedirs(d, mode=0o700, exist_ok=True)
        self.path = os.path.join(d, secrets.token_hex(16))
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        self._f = os.fdopen(fd, "w+b")
        self._h = hashlib.sha256()
        self._head = bytearray()
        self.size = 0

    def write(self, chunk: bytes) -> None:
        self._f.write(chunk)
        self._h.update(chunk)
        if len(self._head) < HEAD:
            self._head += chunk[:HEAD - len(self._head)]
        self.size += len(chunk)

    def body(self) -> Body:
        self._f.flush()
        return Body(self.size, self._h.hexdigest(), bytes(self._head), fileobj=self._f, path=self.path)

    def discard(self) -> None:
        try:
            self._f.close()
        except OSError:
            pass
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


def sweep(state_dir: str, older_than_s: float = 0, now: Optional[float] = None) -> int:
    """Remove spool files left behind by a crash (a live request removes its own). Returns how many."""
    d = os.path.join(state_dir, SPOOL_DIR)
    if not os.path.isdir(d):
        return 0
    cutoff = (time.time() if now is None else now) - older_than_s
    n = 0
    for fn in os.listdir(d):
        p = os.path.join(d, fn)
        try:
            if os.path.islink(p) or os.lstat(p).st_mtime <= cutoff:
                os.unlink(p)
                n += 1
        except OSError:
            continue
    return n
