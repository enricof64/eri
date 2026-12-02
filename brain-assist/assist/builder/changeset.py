# SPDX-License-Identifier: AGPL-3.0-only
"""Typed change sets, their journal and the undo of the last one (SPEC §814.5).

A change set is what ONE approval card asks for: a list of typed operations (`ops`, see `profiles`), frozen with a
hash. When the owner approves, the executor applies the operations in order. Each applied operation leaves a journal
row holding what is needed to take it back (`undo`: ids and the previous definition, never a secret). `undo_last`
reverses the most recent applied set, newest operation first, and refuses when the thing changed since (the owner's
later edit must not be overwritten). The journal doubles as the audit trail: who, what, when, hash, approval.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional

from ..errors import ApiError

SCHEMA = """
CREATE TABLE IF NOT EXISTS builder_changes (
  id TEXT PRIMARY KEY, set_id TEXT NOT NULL, profile TEXT NOT NULL, owner TEXT NOT NULL, op TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '', hash TEXT NOT NULL DEFAULT '',
  applied REAL NOT NULL, undone REAL, undo TEXT NOT NULL DEFAULT '{}')"""

audit = logging.getLogger("brain-assist.builder.audit")
_HOUR: Dict[str, List[float]] = {}
# profile name -> async (owner, principal, undo dict) that takes one operation back (registered by the profile)
REVERSERS: Dict[str, Any] = {}


def register_reverser(profile: str, fn: Any) -> None:
    REVERSERS[profile] = fn


def ensure_schema(c: sqlite3.Connection) -> None:
    c.execute(SCHEMA)


def max_per_hour() -> int:
    try:
        return max(1, int(os.getenv("BUILDER_MAX_CHANGES_PER_HOUR", "20")))
    except ValueError:
        return 20


def hourly_slot(owner: str) -> bool:
    """One proposed change set against the owner's hourly cap (all profiles together)."""
    now = time.time()
    rows = [t for t in _HOUR.get(owner, []) if now - t < 3600]
    if len(rows) >= max_per_hour():
        _HOUR[owner] = rows
        return False
    rows.append(now)
    _HOUR[owner] = rows
    return True


def give_back_hourly(owner: str) -> None:
    if _HOUR.get(owner):
        _HOUR[owner].pop()


def _db() -> sqlite3.Connection:
    from . import vault
    return vault.db()


def record(owner: str, profile: str, set_id: str, op: str, target: str, summary: str, digest: str,
           undo: Optional[Dict[str, Any]]) -> str:
    cid = uuid.uuid4().hex[:12]
    c = _db()
    try:
        with c:
            c.execute("INSERT INTO builder_changes (id, set_id, profile, owner, op, target, summary, hash, applied, undo) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (cid, set_id, profile, owner, op, target[:120], summary[:200], digest, time.time(),
                       json.dumps(undo or {}, ensure_ascii=False)))
    finally:
        c.close()
    return cid


def recent(owner: str, limit: int = 20) -> List[Dict[str, Any]]:
    c = _db()
    try:
        out = []
        for r in c.execute("SELECT * FROM builder_changes WHERE owner=? ORDER BY applied DESC, rowid DESC LIMIT ?",
                           (owner, limit)):
            d = dict(r)
            d["undoable"] = r["undone"] is None and bool(json.loads(r["undo"] or "{}"))
            d.pop("undo", None)
            out.append(d)
        return out
    finally:
        c.close()


def _last_set(owner: str) -> List[Dict[str, Any]]:
    c = _db()
    try:
        head = c.execute("SELECT set_id FROM builder_changes WHERE owner=? AND undone IS NULL "
                         "ORDER BY applied DESC, rowid DESC LIMIT 1", (owner,)).fetchone()
        if head is None:
            return []
        rows = c.execute("SELECT * FROM builder_changes WHERE owner=? AND set_id=? ORDER BY rowid DESC",
                         (owner, head["set_id"])).fetchall()
        return [dict(r) for r in rows if r["undone"] is None]
    finally:
        c.close()


def _mark_undone(cid: str) -> None:
    c = _db()
    try:
        with c:
            c.execute("UPDATE builder_changes SET undone=? WHERE id=?", (time.time(), cid))
    finally:
        c.close()


async def undo_last(owner: str, principal: Any) -> Dict[str, Any]:
    """Reverse the most recent applied change set of `owner`. Newest operation first; stops at the first one that
    cannot be reversed safely (the rest of the set stays applied and journalled)."""
    rows = _last_set(owner)
    if not rows:
        raise ApiError(404, "builder.nothing_to_undo", "there is no applied change to undo")
    done: List[str] = []
    for r in rows:
        undo = json.loads(r["undo"] or "{}")
        if not undo:
            raise ApiError(409, "builder.not_undoable", f"«{r['summary']}» cannot be undone automatically")
        fn = REVERSERS.get(r["profile"])
        if fn is None:
            raise ApiError(501, "builder.profile_unavailable", "this change belongs to a profile that is not loaded")
        await fn(owner, principal, undo)
        _mark_undone(r["id"])
        done.append(r["summary"])
        audit.info("UNDO profile=%s op=%s by=%s target=%s", r["profile"], r["op"], owner, r["target"][:80])
    return {"undone": done}
