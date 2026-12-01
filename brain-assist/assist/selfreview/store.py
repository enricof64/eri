# SPDX-License-Identifier: AGPL-3.0-only
"""The weekly review's state: one SQLite file (`SELF_REVIEW_STORE`, default
/data/self_review.sqlite), SPEC §168.

- `settings`  — a person's choice of mode, day and time (none = the server's defaults);
- `reviews`   — each review that ran (its report, dry run or live), the last
  `KEEP_REVIEWS` per person;
- `proposals` — a recurring problem (cluster key) → the ONE ticket that tracks
  it, so next week's evidence updates that ticket instead of opening another;
- `eval_cases`— eval cases proposed from real failures, waiting for the
  person's one tap (pending → approved | rejected).

Every read takes the person: no function returns someone else's row.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

KEEP_REVIEWS = 12

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS settings (
  person TEXT PRIMARY KEY, mode TEXT, day INTEGER, time TEXT, updated REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS reviews (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, started REAL NOT NULL, finished REAL,
  mode TEXT NOT NULL, trigger TEXT NOT NULL, status TEXT NOT NULL, report TEXT)""",
    "CREATE INDEX IF NOT EXISTS reviews_person ON reviews (person, started)",
    """CREATE TABLE IF NOT EXISTS proposals (
  person TEXT NOT NULL, key TEXT NOT NULL, ticket_id TEXT, ticket_key TEXT, space_id TEXT,
  project_id TEXT, created REAL NOT NULL, updated REAL NOT NULL, weeks INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (person, key))""",
    """CREATE TABLE IF NOT EXISTS eval_cases (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, feedback_id TEXT NOT NULL, status TEXT NOT NULL,
  case_json TEXT NOT NULL, set_name TEXT, created REAL NOT NULL, decided REAL,
  UNIQUE (person, feedback_id))""",
]
_LOCK = threading.Lock()
_READY: set = set()


def path() -> str:
    return os.getenv("SELF_REVIEW_STORE", "/data/self_review.sqlite")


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


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def _x(sql: str, args: tuple = ()) -> int:
    c = _db()
    try:
        return int(c.execute(sql, args).rowcount or 0)
    finally:
        c.close()


# ── settings ────────────────────────────────────────────────────────────────

def get_settings(person: str) -> Dict[str, Any]:
    rows = _q("SELECT mode, day, time FROM settings WHERE person=?", (person,))
    return rows[0] if rows else {"mode": None, "day": None, "time": None}


def put_settings(person: str, **fields: Any) -> Dict[str, Any]:
    """`fields` ⊂ {mode, day, time}; a value None clears that choice (server default)."""
    cur = get_settings(person)
    cur.update({k: v for k, v in fields.items() if k in ("mode", "day", "time")})
    _x("INSERT INTO settings (person, mode, day, time, updated) VALUES (?,?,?,?,?) "
       "ON CONFLICT(person) DO UPDATE SET mode=excluded.mode, day=excluded.day, time=excluded.time, "
       "updated=excluded.updated", (person, cur["mode"], cur["day"], cur["time"], time.time()))
    return get_settings(person)


def people_with_settings() -> List[str]:
    return [r["person"] for r in _q("SELECT person FROM settings ORDER BY person")]


# ── reviews ─────────────────────────────────────────────────────────────────

def _review(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        r["report"] = json.loads(r["report"]) if r.get("report") else None
    except ValueError:
        r["report"] = None
    return r


def start_review(person: str, mode: str, trigger: str) -> Dict[str, Any]:
    rid = "rv_" + uuid.uuid4().hex[:20]
    _x("INSERT INTO reviews (id, person, started, mode, trigger, status) VALUES (?,?,?,?,?,?)",
       (rid, person, time.time(), mode, trigger, "running"))
    return {"id": rid, "person": person, "mode": mode, "trigger": trigger, "status": "running"}


def finish_review(rid: str, status: str, report: Optional[Dict[str, Any]]) -> None:
    _x("UPDATE reviews SET status=?, finished=?, report=? WHERE id=?",
       (status, time.time(), json.dumps(report, ensure_ascii=False, default=str) if report else None, rid))
    row = _q("SELECT person FROM reviews WHERE id=?", (rid,))
    if row:
        _x("DELETE FROM reviews WHERE person=? AND id NOT IN (SELECT id FROM reviews WHERE person=? "
           "ORDER BY started DESC LIMIT ?)", (row[0]["person"], row[0]["person"], KEEP_REVIEWS))


def latest_review(person: str, *, scheduled_only: bool = False) -> Optional[Dict[str, Any]]:
    extra = " AND trigger='schedule'" if scheduled_only else ""
    rows = _q(f"SELECT * FROM reviews WHERE person=?{extra} ORDER BY started DESC LIMIT 1", (person,))
    return _review(rows[0]) if rows else None


def running(person: str, stale_s: float = 1800.0) -> bool:
    """A review of the person still running (one younger than `stale_s`: a
    restart in the middle leaves a row that must not block forever)."""
    return bool(_q("SELECT 1 FROM reviews WHERE person=? AND status='running' AND started>?",
                   (person, time.time() - stale_s)))


# ── proposals (cluster key → ticket) ────────────────────────────────────────

def proposal(person: str, key: str) -> Optional[Dict[str, Any]]:
    rows = _q("SELECT * FROM proposals WHERE person=? AND key=?", (person, key))
    return rows[0] if rows else None


def save_proposal(person: str, key: str, ticket: Dict[str, Any], *, new: bool) -> None:
    now = time.time()
    if new:
        _x("INSERT INTO proposals (person, key, ticket_id, ticket_key, space_id, project_id, created, updated, "
           "weeks) VALUES (?,?,?,?,?,?,?,?,1) ON CONFLICT(person, key) DO UPDATE SET "
           "ticket_id=excluded.ticket_id, ticket_key=excluded.ticket_key, space_id=excluded.space_id, "
           "project_id=excluded.project_id, created=excluded.created, updated=excluded.updated, weeks=1",
           (person, key, ticket.get("id"), ticket.get("key"), ticket.get("space_id"), ticket.get("project_id"),
            now, now))
    else:
        _x("UPDATE proposals SET updated=?, weeks=weeks+1 WHERE person=? AND key=?", (now, person, key))


# ── eval cases from real failures ───────────────────────────────────────────

def _case(r: Dict[str, Any]) -> Dict[str, Any]:
    try:
        r["case"] = json.loads(r.pop("case_json") or "{}")
    except ValueError:
        r["case"] = {}
    return r


def eval_case_for(person: str, feedback_id: str) -> Optional[Dict[str, Any]]:
    rows = _q("SELECT * FROM eval_cases WHERE person=? AND feedback_id=?", (person, feedback_id))
    return _case(rows[0]) if rows else None


def add_eval_case(person: str, feedback_id: str, case: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """A pending proposal; None when that report already had one (any state)."""
    eid = "ev_" + uuid.uuid4().hex[:20]
    n = _x("INSERT OR IGNORE INTO eval_cases (id, person, feedback_id, status, case_json, created) "
           "VALUES (?,?,?,?,?,?)", (eid, person, feedback_id, "pending",
                                    json.dumps(case, ensure_ascii=False), time.time()))
    return get_eval_case(person, eid) if n else None


def get_eval_case(person: str, eid: str) -> Optional[Dict[str, Any]]:
    rows = _q("SELECT * FROM eval_cases WHERE person=? AND id=?", (person, eid))
    return _case(rows[0]) if rows else None


def pending_eval_cases(person: str) -> List[Dict[str, Any]]:
    return [_case(r) for r in _q("SELECT * FROM eval_cases WHERE person=? AND status='pending' "
                                 "ORDER BY created", (person,))]


def decide_eval_case(person: str, eid: str, status: str, set_name: Optional[str] = None) -> bool:
    """pending → approved | rejected; one winner."""
    return _x("UPDATE eval_cases SET status=?, decided=?, set_name=? WHERE person=? AND id=? AND status='pending'",
              (status, time.time(), set_name, person, eid)) == 1


def set_eval_case_json(person: str, eid: str, case: Dict[str, Any]) -> None:
    _x("UPDATE eval_cases SET case_json=? WHERE person=? AND id=?",
       (json.dumps(case, ensure_ascii=False), person, eid))
