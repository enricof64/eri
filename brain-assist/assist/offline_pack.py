# SPDX-License-Identifier: AGPL-3.0-only
"""The pocket pack for offline use (SPEC §895): one JSON the apps keep on the phone.

Person, main contacts, pinned and recent memories, open tasks, 30 days of
calendar and the documents the person marked as key. Everything comes from the
accessors the app routes already use, for the caller's OWN user only: nothing
here widens a scope. A section that fails is left empty and named in `errors`
(a pack with a hole is better than no pack). The size is capped.
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from . import brain, brain_app
from .auth import Principal
from .errors import ApiError
from .tasks import service as task_service

VERSION = 1
CALENDAR_DAYS = 30
PINNED_TAG = "pinned"
KEY_DOC_TAG = "key-document"
MAX_CONTACTS = 100
MAX_PINNED = 100
MAX_RECENT = 200
MAX_TASKS = 300
MAX_EVENTS = 500
MAX_DOCS = 50
MEMORY_TEXT = 1500
DOC_NOTE = 500
MAX_BYTES = 5 * 1024 * 1024        # SPEC §1: target size under 5 MB


def parse_cursor(since: Optional[str]) -> Optional[datetime]:
    """`since` is a `cursor` an earlier pack returned (an ISO UTC instant)."""
    s = (since or "").strip()
    if not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(422, "offline_pack.bad_cursor", "since must be a cursor from an earlier pack")
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _when(m: Dict[str, Any]) -> str:
    return str(m.get("updated_at") or m.get("created_at") or "")


def _changed(m: Dict[str, Any], since: Optional[datetime]) -> bool:
    if since is None:
        return True
    raw = _when(m)
    try:
        t = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return True                  # no usable date: send it rather than lose it
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)) >= since


def _tags(m: Dict[str, Any]) -> List[str]:
    return [str(t).lower() for t in ((m.get("metadata") or {}).get("tags") or m.get("tags") or [])]


def _mem(m: Dict[str, Any]) -> Dict[str, Any]:
    md = m.get("metadata") or {}
    return {"id": m.get("id"), "text": str(m.get("memory") or m.get("text") or "")[:MEMORY_TEXT],
            "category": md.get("category") or m.get("category"), "tags": _tags(m),
            "updated_at": _when(m) or None}


def _rows(d: Any, *keys: str) -> List[Any]:
    if isinstance(d, list):
        return d
    for k in keys:
        if isinstance(d.get(k) if isinstance(d, dict) else None, list):
            return d[k]
    return []


async def _memories(uid: str, since: Optional[datetime]) -> Dict[str, Any]:
    allm = await brain_app.memories_filtered(uid, "", 1000, None, None, "memory")
    pinned = [_mem(m) for m in allm if PINNED_TAG in _tags(m)][:MAX_PINNED]
    recent = [_mem(m) for m in allm if PINNED_TAG not in _tags(m) and _changed(m, since)][:MAX_RECENT]
    return {"pinned": pinned, "recent": recent}


async def _documents(uid: str) -> List[Dict[str, Any]]:
    out = []
    for m in await brain_app.memories_filtered(uid, "", 1000, None, KEY_DOC_TAG, None):
        md = m.get("metadata") or {}
        out.append({"doc_id": md.get("doc_id"), "title": md.get("title"), "source": md.get("source"),
                    "note": str(m.get("memory") or "")[:DOC_NOTE]})
    return out[:MAX_DOCS]


async def _tasks(p: Principal) -> List[Dict[str, Any]]:
    ctx = await task_service.for_principal(p)
    _, tasks = await task_service.all_tasks(ctx)
    return [{"id": t.ref, "title": t.title, "due_date": t.due, "priority": t.priority,
             "project_id": t.list_id, "description": t.notes} for t in tasks if not t.done][:MAX_TASKS]


async def _calendar(uid: str, now: datetime) -> List[Any]:
    d = await brain.calendar_events(uid, now.date().isoformat(),
                                    (now + timedelta(days=CALENDAR_DAYS)).date().isoformat())
    return _rows(d, "events", "results")[:MAX_EVENTS]


async def _contacts(uid: str) -> List[Any]:
    return _rows(await brain.contacts(uid, "", MAX_CONTACTS), "contacts", "results")[:MAX_CONTACTS]


def _size(pack: Dict[str, Any]) -> int:
    return len(json.dumps(pack, ensure_ascii=False, separators=(",", ":")).encode())


def _fit(pack: Dict[str, Any], limit: int) -> None:
    """Over the cap: drop the oldest recent memories, then the oldest pinned ones. Says so."""
    mem = pack["memories"]
    while _size(pack) > limit and (mem["recent"] or mem["pinned"]):
        (mem["recent"] if mem["recent"] else mem["pinned"]).pop()
        pack["truncated"] = True


async def build(p: Principal, since: Optional[str] = None, limit: int = MAX_BYTES) -> Dict[str, Any]:
    cut = parse_cursor(since)
    uid = p.ensure_own(None)                       # the caller's own user, never another scope
    now = datetime.now(timezone.utc)
    names = ["person", "contacts", "memories", "tasks", "calendar", "documents"]
    res = await asyncio.gather(
        brain.persona(uid), _contacts(uid), _memories(uid, cut), _tasks(p), _calendar(uid, now),
        _documents(uid), return_exceptions=True)
    errors: Dict[str, str] = {}
    got: Dict[str, Any] = {}
    for name, r in zip(names, res):
        if isinstance(r, BaseException):
            if isinstance(r, asyncio.CancelledError):
                raise r
            errors[name] = getattr(r, "code", None) or type(r).__name__
            got[name] = {"pinned": [], "recent": []} if name == "memories" else ([] if name != "person" else "")
        else:
            got[name] = r
    pack: Dict[str, Any] = {
        "version": VERSION, "generated_at": now.isoformat(), "cursor": now.isoformat(),
        "user_id": uid, "incremental": cut is not None, "truncated": False,
        "person": got["person"], "contacts": got["contacts"], "memories": got["memories"],
        "tasks": got["tasks"], "calendar": got["calendar"], "documents": got["documents"],
        "errors": errors}
    _fit(pack, limit)
    return pack
