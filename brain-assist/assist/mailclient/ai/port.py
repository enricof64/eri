# SPDX-License-Identifier: MPL-2.0
"""The seam between the AI layer (Python) and the mail core (HTTP). The AI layer needs exactly these things from the core:

  load_thread(box, thread_id)   -> {"messages": [...oldest first...], "truncated": bool, "stale": bool}
        each message: id, mine, who, date, subject, text (cleaned plain text), has_att, att_names
  put_annotation(box, target_id, kind, payload)  -> None
        stores a verdict / summary / Explain record next to the message or thread in the core's annotations endpoint
  sample_sent(box, limit) -> [plain texts of the person's own sent mail]   (style learning, opt-in)
  context(uid, box, thread) -> [{kind: crm|calendar|thread|memory|document, id, label, text}]   READ-ONLY lookups made by the server,
        never by the model: the drafting model has no tools

`PythonCore` is today's in-process mail service. A Rust core implements the same two calls over HTTP (the contract is
docs/dev/eri-mail-core-contract.md once published); `MemoryCore` is the deterministic fake the tests use. Nothing else of the core
is assumed here, and nothing in this layer writes to a mailbox.
"""
from __future__ import annotations

from typing import Any, Dict, List, Protocol, Tuple


class CorePort(Protocol):
    async def load_thread(self, box: Any, thread_id: str) -> Dict[str, Any]: ...
    async def put_annotation(self, box: Any, target_id: str, kind: str, payload: Dict[str, Any]) -> None: ...
    async def sample_sent(self, box: Any, limit: int) -> List[str]: ...
    async def context(self, uid: str, box: Any, thread: Dict[str, Any]) -> List[Dict[str, Any]]: ...


class PythonCore:
    async def load_thread(self, box: Any, thread_id: str) -> Dict[str, Any]:
        from . import thread
        return await thread.load_python(box, thread_id)

    async def put_annotation(self, box: Any, target_id: str, kind: str, payload: Dict[str, Any]) -> None:
        return None                                # the in-process core has no annotations table: results live in the vault only

    async def sample_sent(self, box: Any, limit: int) -> List[str]:
        return []                                  # not wired in-process: the core contract will provide the sent folder

    async def context(self, uid: str, box: Any, thread: Dict[str, Any]) -> List[Dict[str, Any]]:
        from . import context
        return await context.gather(uid, box, thread)      # CRM, calendar and memories from the Brain, read-only, off unless MAIL_AI_REPLY_CONTEXT


class MemoryCore:
    """Threads and annotations in memory. `threads[thread_id]` is a list of message dicts in the shape above."""

    def __init__(self, threads: Dict[str, List[Dict[str, Any]]] | None = None):
        self.threads = threads or {}
        self.annotations: List[Tuple[str, str, str, Dict[str, Any]]] = []
        self.loads = 0
        self.sent: List[str] = []
        self.ctx: List[Dict[str, Any]] = []

    async def load_thread(self, box: Any, thread_id: str) -> Dict[str, Any]:
        self.loads += 1
        return {"messages": [dict(m) for m in self.threads.get(thread_id, [])], "truncated": False, "stale": False}

    async def put_annotation(self, box: Any, target_id: str, kind: str, payload: Dict[str, Any]) -> None:
        self.annotations.append((box.id, target_id, kind, payload))

    async def sample_sent(self, box: Any, limit: int) -> List[str]:
        return list(self.sent[:limit])

    async def context(self, uid: str, box: Any, thread: Dict[str, Any]) -> List[Dict[str, Any]]:
        return [dict(c) for c in self.ctx]


_CORE: CorePort = PythonCore()


def core() -> CorePort:
    return _CORE


def use(c: CorePort) -> None:
    global _CORE
    _CORE = c
