# SPDX-License-Identifier: MPL-2.0
"""The context strip for reply drafting (M6): READ-ONLY lookups the SERVER makes before the model is asked, never the model.

Three sources, each best effort with a short timeout (a source that fails is a draft without it): the CRM contact of each outside
sender, the person's own calendar for the next two weeks (busy times only, no titles, no attendees), and a few memories close to the
subject. Off unless the operator sets `MAIL_AI_REPLY_CONTEXT`; nothing here writes anywhere, and nothing here is logged but counts.
"""
from __future__ import annotations

import asyncio
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

_TIMEOUT_S = 6.0
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def enabled() -> bool:
    return os.getenv("MAIL_AI_REPLY_CONTEXT", "").strip().lower() in ("1", "true", "yes", "on")


def _rows(d: Any, *keys: str) -> List[Any]:
    if isinstance(d, list):
        return d
    for k in keys:
        if isinstance(d, dict) and isinstance(d.get(k), list):
            return d[k]
    return []


def _t(v: Any, n: int) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()[:n]


async def _crm(uid: str, thread: Dict[str, Any]) -> List[Dict[str, Any]]:
    from ... import brain
    senders: List[str] = []
    for m in thread.get("messages") or []:
        if not m.get("mine"):
            w = _t(m.get("who"), 120)
            if w and w not in senders:
                senders.append(w)
    out: List[Dict[str, Any]] = []
    for who in senders[:2]:
        m = _EMAIL.search(who)
        q = m.group(0) if m else re.sub(r"<.*?>", "", who).strip()
        if not q:
            continue
        for c in _rows(await brain.contacts(uid, q, 1), "contacts", "results")[:1]:
            if not isinstance(c, dict):
                continue
            bits = [f"{k}: {_t(c.get(k), 160)}" for k in ("name", "company", "title", "notes", "last_interaction") if c.get(k)]
            if bits:
                out.append({"kind": "crm", "id": _t(c.get("id") or q, 40), "label": _t(c.get("name") or q, 60), "text": "; ".join(bits)})
    return out


async def _calendar(uid: str) -> List[Dict[str, Any]]:
    from ... import brain
    now = datetime.now(timezone.utc)
    ev = _rows(await brain.calendar_events(uid, now.date().isoformat(), (now + timedelta(days=14)).date().isoformat()), "events", "results")
    busy = [f"{_t(e.get('start'), 25)} to {_t(e.get('end'), 25)}" for e in ev[:30] if isinstance(e, dict) and e.get("start")]
    return [{"kind": "calendar", "id": "next14", "label": "Busy times, next 14 days", "text": "Busy: " + "; ".join(busy)}] if busy else []


async def _memory(uid: str, thread: Dict[str, Any]) -> List[Dict[str, Any]]:
    from ... import brain
    msgs = thread.get("messages") or []
    q = _t(msgs[-1].get("subject") if msgs else "", 120)
    if not q:
        return []
    return [{"kind": "memory", "id": _t(m.get("id") or i, 40), "label": "Memory", "text": _t(m.get("memory") or m.get("text"), 300)}
            for i, m in enumerate(await brain.search_memories(q, uid, 3)) if isinstance(m, dict) and (m.get("memory") or m.get("text"))]


async def gather(uid: str, box: Any, thread: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not enabled():
        return []
    res = await asyncio.gather(*[asyncio.wait_for(f, _TIMEOUT_S) for f in (_crm(uid, thread), _calendar(uid), _memory(uid, thread))], return_exceptions=True)
    out: List[Dict[str, Any]] = []
    for r in res:
        if isinstance(r, list):
            out.extend(r)
    return out[:8]
