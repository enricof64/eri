# SPDX-License-Identifier: AGPL-3.0-only
"""Attachments of a profile mail: the interface to the quarantine/antivirus/sandbox gate (SPEC §844, §845.5).

Contract, independent of the gate's branch:

- `AttachmentSource.fetch(acc, message_id, name)` returns the bytes of ONE attachment or None. Today himalaya lists names only, so the
  default source returns None and every attachment is reported `not_opened`: nothing is read, nothing is archived.
- `AttachmentScanner.scan(owner, name, data, sender, open_in_sandbox)` returns a `Outcome`. The default adapter calls
  `attachment_gate.scan` when that module exists, else everything is `blocked`.
- A TRUSTED sender's files skip the OPENING sandbox (`open_in_sandbox=False`) but are ALWAYS antivirus-scanned. A scanner that has no
  antivirus-only mode (`av_only_supported = False`) is asked to do the full pipeline instead: there is no path without a scan.
- `owner` is the person whose mailbox received the file, never a value taken from the mail.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, List, Optional, Protocol

MAX_FILES = 5


@dataclass
class Outcome:
    name: str
    verdict: str                 # delivered | clean | rejected | blocked | not_opened
    reason: str = ""
    sha256: str = ""
    kind: str = ""
    text: str = ""               # untrusted-wrapped extract, only when the sandbox opened it
    scanned: bool = False        # an antivirus scan really ran and passed
    sandboxed: bool = False      # the file was opened in the sandbox
    images: List[Any] = field(default_factory=list)   # re-encoded safe PNGs from the gate (base64), for a vision model


class AttachmentSource(Protocol):
    async def fetch(self, acc: Any, message_id: str, name: str) -> Optional[bytes]: ...


class AttachmentScanner(Protocol):
    av_only_supported: bool

    def scan(self, owner: str, name: str, data: bytes, sender: str, open_in_sandbox: bool) -> Outcome: ...


class NoBytes:
    async def fetch(self, acc: Any, message_id: str, name: str) -> Optional[bytes]:
        return None


class HimalayaSource:
    """Downloads the bytes through himalaya (private temp dir, size cap). A failure is `not_opened`, never an exception."""

    async def fetch(self, acc: Any, message_id: str, name: str) -> Optional[bytes]:
        from . import himalaya
        try:
            return await himalaya.fetch_attachment(acc, message_id, name)
        except himalaya.MailError:
            return None


class BlockingScanner:
    av_only_supported = False

    def scan(self, owner: str, name: str, data: bytes, sender: str, open_in_sandbox: bool) -> Outcome:
        return Outcome(name, "blocked", "gate_not_configured")


class GateScanner:
    """Adapter over `attachment_gate.scan` (the sandbox branch). No antivirus-only mode there: a trusted file goes through the full gate."""
    av_only_supported = False

    def scan(self, owner: str, name: str, data: bytes, sender: str, open_in_sandbox: bool) -> Outcome:
        try:
            from . import attachment_gate
        except ImportError:
            return Outcome(name, "blocked", "gate_not_available")
        v = attachment_gate.scan(owner, name, data, sender=sender)
        return Outcome(name, v.verdict, v.reason, v.sha256, v.kind, v.text, scanned=v.verdict == "delivered",
                       sandboxed=v.verdict == "delivered", images=list(v.images or []))


async def process(owner: str, acc: Any, message_id: str, names: List[str], sender: str, trusted: bool,
                  source: Optional[AttachmentSource] = None, scanner: Optional[AttachmentScanner] = None,
                  keep: Optional[dict] = None) -> List[Outcome]:
    """`keep`, when given, receives {name: bytes} of the files fetched (the intake archive needs the original bytes)."""
    source, scanner = source or default_source(), scanner or default_scanner()
    out: List[Outcome] = []
    for name in names[:MAX_FILES]:
        data = await source.fetch(acc, message_id, name)
        if data is None:
            out.append(Outcome(name, "not_opened", "bytes_unavailable"))
            continue
        if keep is not None:
            keep[name] = data
        # trusted: no opening sandbox, but never without a scan; a scanner without an AV-only mode runs the full pipeline
        open_in_sandbox = not (trusted and scanner.av_only_supported)
        o = await asyncio.to_thread(scanner.scan, owner, name, data, sender, open_in_sandbox)
        if o.verdict in ("delivered", "clean") and not o.scanned:
            o = Outcome(name, "blocked", "scanner_did_not_scan")      # a verdict without a scan is never accepted
        out.append(o)
    return out


def default_scanner() -> AttachmentScanner:
    return GateScanner()


def default_source() -> AttachmentSource:
    return HimalayaSource()
