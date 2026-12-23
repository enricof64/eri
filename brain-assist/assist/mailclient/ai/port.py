# SPDX-License-Identifier: MPL-2.0
"""The seam between the AI layer (Python) and the mail core (HTTP). The AI layer needs exactly two things from the core:

  load_thread(box, thread_id)   -> {"messages": [...oldest first...], "truncated": bool, "stale": bool}
        each message: id, mine, who, date, subject, text (cleaned plain text), has_att, att_names
  put_annotation(box, target_id, kind, payload)  -> None
        stores a verdict / summary / Explain record next to the message or thread in the core's annotations endpoint

`PythonCore` is today's in-process mail service. A Rust core implements the same two calls over HTTP (the contract is
docs/dev/eri-mail-core-contract.md once published); `MemoryCore` is the deterministic fake the tests use. Nothing else of the core
is assumed here, and nothing in this layer writes to a mailbox.
"""
from __future__ import annotations

from typing import Any, Dict, List, Protocol, Tuple


class CorePort(Protocol):
    async def load_thread(self, box: Any, thread_id: str) -> Dict[str, Any]: ...
    async def put_annotation(self, box: Any, target_id: str, kind: str, payload: Dict[str, Any]) -> None: ...


class PythonCore:
    async def load_thread(self, box: Any, thread_id: str) -> Dict[str, Any]:
        from . import thread
        return await thread.load_python(box, thread_id)

    async def put_annotation(self, box: Any, target_id: str, kind: str, payload: Dict[str, Any]) -> None:
        return None                                # the in-process core has no annotations table: results live in the vault only


class MemoryCore:
    """Threads and annotations in memory. `threads[thread_id]` is a list of message dicts in the shape above."""

    def __init__(self, threads: Dict[str, List[Dict[str, Any]]] | None = None):
        self.threads = threads or {}
        self.annotations: List[Tuple[str, str, str, Dict[str, Any]]] = []
        self.loads = 0

    async def load_thread(self, box: Any, thread_id: str) -> Dict[str, Any]:
        self.loads += 1
        return {"messages": [dict(m) for m in self.threads.get(thread_id, [])], "truncated": False, "stale": False}

    async def put_annotation(self, box: Any, target_id: str, kind: str, payload: Dict[str, Any]) -> None:
        self.annotations.append((box.id, target_id, kind, payload))


_CORE: CorePort = PythonCore()


def core() -> CorePort:
    return _CORE


def use(c: CorePort) -> None:
    global _CORE
    _CORE = c
