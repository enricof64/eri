# SPDX-License-Identifier: AGPL-3.0-only
"""«Non va» reports: one SQLite file (`CHAT_FEEDBACK_STORE`, default
/data/chat_feedback.sqlite), SPEC §152.

One row per (assistant message, person): the note, the bounded trace that was
diagnosed, the verdict, the ticket and the state (`queued` → `running` →
`done` | `failed`). Every read takes the person: no function returns someone
else's row.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

STATES = ("queued", "running", "done", "failed")

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS feedback (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, owner TEXT NOT NULL, space_id TEXT,
  conversation_id TEXT NOT NULL, message_id TEXT NOT NULL, note TEXT, principal TEXT,
  status TEXT NOT NULL, trace TEXT, verdict TEXT, ticket TEXT, error TEXT,
  created REAL NOT NULL, updated REAL NOT NULL, UNIQUE (message_id, person))""",
    "CREATE INDEX IF NOT EXISTS feedback_person ON feedback (person, created)",
    "CREATE INDEX IF NOT EXISTS feedback_status ON feedback (status)",
]
_JSON = ("trace", "verdict", "ticket")
_LOCK = threading.Lock()
_READY: set = set()


def path() -> str:
    return os.getenv("CHAT_FEEDBACK_STORE", "/data/chat_feedback.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    if p not in _READY:
        with _LOCK:
            for s in _SCHEMA:
                c.execute(s)
            _READY.add(p)
    return c


def _row(r: Optional[sqlite3.Row]) -> Optional[Dict[str, Any]]:
    if r is None:
        return None
    d = dict(r)
    for k in _JSON:
        try:
            d[k] = json.loads(d[k]) if d.get(k) else None
        except ValueError:
            d[k] = None
    return d


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        return [_row(r) for r in c.execute(sql, args).fetchall()]  # type: ignore[misc]
    finally:
        c.close()


def _x(sql: str, args: tuple = ()) -> int:
    c = _db()
    try:
        return int(c.execute(sql, args).rowcount or 0)
    finally:
        c.close()


def get(fid: str) -> Optional[Dict[str, Any]]:
    rows = _q("SELECT * FROM feedback WHERE id=?", (fid,))
    return rows[0] if rows else None


def for_message(message_id: str, person: str) -> Optional[Dict[str, Any]]:
    rows = _q("SELECT * FROM feedback WHERE message_id=? AND person=?", (message_id, person))
    return rows[0] if rows else None


def count_since(person: str, since: float) -> int:
    rows = _q("SELECT COUNT(*) AS n FROM feedback WHERE person=? AND created>=?", (person, since))
    return int(rows[0]["n"]) if rows else 0


def create(*, person: str, owner: str, space_id: Optional[str], conversation_id: str,
           message_id: str, note: str, principal: str) -> Dict[str, Any]:
    """A new queued report, or the person's existing one for that message
    (a failed one is queued again with the new note)."""
    now = time.time()
    fid = "fb_" + uuid.uuid4().hex[:20]
    c = _db()
    try:
        c.execute("BEGIN IMMEDIATE")
        old = c.execute("SELECT * FROM feedback WHERE message_id=? AND person=?",
                        (message_id, person)).fetchone()
        if old is None:
            c.execute("INSERT INTO feedback (id, person, owner, space_id, conversation_id, message_id, "
                      "note, principal, status, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (fid, person, owner, space_id, conversation_id, message_id, note, principal,
                       "queued", now, now))
        elif old["status"] == "failed":
            fid = old["id"]
            c.execute("UPDATE feedback SET status='queued', note=?, principal=?, error=NULL, updated=? "
                      "WHERE id=?", (note or old["note"], principal, now, fid))
        else:
            fid = old["id"]
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        raise
    finally:
        c.close()
    return get(fid)  # type: ignore[return-value]


def claim(fid: str) -> bool:
    """queued → running; one winner."""
    return _x("UPDATE feedback SET status='running', updated=? WHERE id=? AND status='queued'",
              (time.time(), fid)) == 1


def finish(fid: str, status: str, *, trace: Any = None, verdict: Any = None, ticket: Any = None,
           error: Optional[str] = None) -> None:
    sets, args = ["status=?", "updated=?"], [status, time.time()]
    for k, v in (("trace", trace), ("verdict", verdict), ("ticket", ticket)):
        if v is not None:
            sets.append(f"{k}=?")
            args.append(json.dumps(v, ensure_ascii=False, default=str))
    sets.append("error=?")
    args.append(error)
    _x(f"UPDATE feedback SET {', '.join(sets)} WHERE id=?", (*args, fid))


def pending() -> List[str]:
    """Reports to (re)run after a restart: queued, or running when it stopped."""
    return [r["id"] for r in _q("SELECT id FROM feedback WHERE status IN ('queued','running') "
                                "ORDER BY created")]


def requeue(fid: str) -> None:
    _x("UPDATE feedback SET status='queued', updated=? WHERE id=? AND status='running'",
       (time.time(), fid))


def done_since(person: str, since: float, until: Optional[float] = None) -> List[Dict[str, Any]]:
    """The person's diagnosed reports created in [since, until) (SPEC §168: the weekly review)."""
    return _q("SELECT * FROM feedback WHERE person=? AND status='done' AND created>=? AND created<? "
              "ORDER BY created", (person, since, until if until is not None else time.time() + 1))


def people() -> List[str]:
    """Everyone who ever sent a «Non va» report."""
    return [r["person"] for r in _q("SELECT DISTINCT person FROM feedback ORDER BY person")]


# ── retention (class `feedback`, audit 2026-12-04 P-6/P-15) ────────────────────────────────────────────────

def old_with_text(person: str, before: float, limit: int) -> List[Dict[str, Any]]:
    """Reports of `person` created before `before` that still hold the person's words (trace or note)."""
    return _q("SELECT id, created, status, verdict FROM feedback WHERE person=? AND created<? "
              "AND (trace IS NOT NULL OR (note IS NOT NULL AND note<>'')) ORDER BY created LIMIT ?",
              (person, before, limit))


def purge_text(fid: str) -> int:
    """Drop the copy of the conversation (trace) and the note; the verdict and the ticket link stay."""
    return _x("UPDATE feedback SET trace=NULL, note='' WHERE id=?", (fid,))
