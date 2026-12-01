# SPDX-License-Identifier: AGPL-3.0-only
"""Entity pages: the persisted form of «what I know about X» (SPEC 807 M3). A HOOK until the wiki feature exists.

The pure part is here: which entities deserve a page, when a page must be regenerated (the hash of its evidence
ids), how many per night, and the privacy rules. The part that writes a wiki page is a registered callable: the
wiki feature (SPEC 806) calls `register_writer` when it is on. Until then `refresh` only returns the plan, so nothing
is written anywhere and no flag has to be consulted here.

Rules (all enforced by `plan`):
* a page whose front matter says `generated: false` was edited by a person: it is never regenerated;
* a Person entity gets a page only when `requested` (created on request, never in bulk), and never from
  evidence the owner alone may know: the caller passes only evidence the page's readers may see;
* at most `limit` pages per run, the most changed first; a page whose evidence hash is unchanged is skipped.
"""
import hashlib
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

_writer: Optional[Callable[[Dict[str, Any]], Any]] = None


def register_writer(fn: Optional[Callable[[Dict[str, Any]], Any]]) -> None:
    """The wiki feature registers how a generated entity page is written (None unregisters)."""
    global _writer
    _writer = fn


def writer_registered() -> bool:
    return _writer is not None


def evidence_hash(evidence_ids: Iterable[str]) -> str:
    return hashlib.sha256("\x00".join(sorted({str(e) for e in evidence_ids})).encode()).hexdigest()[:16]


def plan(entities: Sequence[Dict[str, Any]], existing: Dict[str, Dict[str, Any]], limit: int = 10,
         requested: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """entities: [{name, type, evidence_ids}] (evidence already filtered to what the page's readers may see);
    existing: {name: {hash, generated}}; returns the pages to (re)generate tonight, at most `limit`."""
    asked = {str(r).lower() for r in requested}
    todo = []
    for e in entities:
        name = e.get("name") or ""
        ev = list(e.get("evidence_ids") or [])
        if not name or not ev:
            continue                                   # no evidence, no page
        if (e.get("type") or "").lower() == "person" and name.lower() not in asked:
            continue                                   # people only on request
        cur = existing.get(name) or {}
        if cur and cur.get("generated") is False:
            continue                                   # a human edited it: hands off
        h = evidence_hash(ev)
        if cur.get("hash") == h:
            continue
        todo.append({"entity": name, "type": e.get("type") or "Entity", "evidence_ids": ev, "hash": h,
                     "front_matter": {"type": "entity", "entity": name, "evidence": ev, "generated": True}})
    todo.sort(key=lambda p: (-len(p["evidence_ids"]), p["entity"]))
    return todo[:max(0, limit)]


def refresh(entities: Sequence[Dict[str, Any]], existing: Dict[str, Dict[str, Any]], limit: int = 10,
            requested: Iterable[str] = ()) -> Dict[str, Any]:
    pages = plan(entities, existing, limit, requested)
    written = 0
    if _writer is not None:
        for p in pages:
            _writer(p)
            written += 1
    return {"planned": pages, "written": written, "writer": writer_registered()}
