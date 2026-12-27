# SPDX-License-Identifier: MPL-2.0
"""What the ingest remembers: sqlite in `/data/people-ingest.sqlite` (`PEOPLE_INGEST_STORE`). **Hashes, masked labels, contact ids,
counts and days only: never an address, a name or a text.**

`candidates`: an address that could not be matched with certainty (several contacts, or a number without its country): one row per
(person, hash), state `pending` | `dismissed` | `linked`. `links`: a person's decision, hash -> contact id; the next run sends the
days of that address as the contact's.

`summaries`: for each entry the job gave a short text (source, day, target): the hash of the day's inputs, the hash of the text it
wrote and a state (`ok` | `empty` | `pinned`). Hashes only: the text itself lives in the contact's row, the messages nowhere.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    id TEXT PRIMARY KEY, user_id TEXT NOT NULL, source TEXT NOT NULL, key_hash TEXT NOT NULL, label TEXT NOT NULL,
    why TEXT NOT NULL, suggested TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
    first_day TEXT NOT NULL, last_day TEXT NOT NULL, n INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL,
    UNIQUE (user_id, key_hash)
);
CREATE TABLE IF NOT EXISTS cursors (user_id TEXT NOT NULL, source TEXT NOT NULL, day TEXT NOT NULL, updated REAL NOT NULL,
    PRIMARY KEY (user_id, source));
CREATE TABLE IF NOT EXISTS links (user_id TEXT NOT NULL, key_hash TEXT NOT NULL, person_id INTEGER NOT NULL, created REAL NOT NULL,
    PRIMARY KEY (user_id, key_hash));
CREATE TABLE IF NOT EXISTS summaries (user_id TEXT NOT NULL, skey TEXT NOT NULL, day TEXT NOT NULL, inputs_hash TEXT NOT NULL,
    note_hash TEXT NOT NULL, state TEXT NOT NULL, updated REAL NOT NULL, PRIMARY KEY (user_id, skey));
"""
_LOCK = threading.Lock()
_READY: set = set()
STATES = ("pending", "dismissed", "linked")


def path() -> str:
    return os.getenv("PEOPLE_INGEST_STORE", "/data/people-ingest.sqlite")


def reset() -> None:
    _READY.clear()


def _run(sql: str, args: tuple = (), many: bool = False) -> List[Dict[str, Any]]:
    with _LOCK:
        p = path()
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        c = sqlite3.connect(p, timeout=10)
        c.row_factory = sqlite3.Row
        try:
            if p not in _READY:
                c.executescript(_SCHEMA)
                _READY.add(p)
            cur = c.execute(sql, args)
            rows = [dict(r) for r in cur.fetchall()] if many else []
            c.commit()
            return rows
        finally:
            c.close()


def links(user_id: str) -> Dict[str, int]:
    return {r["key_hash"]: int(r["person_id"]) for r in _run("SELECT key_hash, person_id FROM links WHERE user_id=?", (user_id,), many=True)}


def dismissed(user_id: str) -> set:
    return {r["key_hash"] for r in _run("SELECT key_hash FROM candidates WHERE user_id=? AND state='dismissed'", (user_id,), many=True)}


def upsert_candidate(user_id: str, source: str, key_hash: str, label: str, why: str, suggested: List[int], day: str, n: int) -> None:
    """A new candidate, or the same one seen again (days widen, the count is the largest seen: a window is read again each run)."""
    cur = _run("SELECT * FROM candidates WHERE user_id=? AND key_hash=?", (user_id, key_hash), many=True)
    sug = json.dumps(sorted(int(i) for i in suggested)[:10])
    if not cur:
        _run("INSERT INTO candidates (id,user_id,source,key_hash,label,why,suggested,state,first_day,last_day,n,updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
             (uuid.uuid4().hex[:16], user_id, source, key_hash, label, why, sug, "pending", day, day, int(n), time.time()))
        return
    c = cur[0]
    if c["state"] != "pending":
        return
    _run("UPDATE candidates SET first_day=?, last_day=?, n=?, why=?, suggested=?, updated=? WHERE id=?",
         (min(c["first_day"], day), max(c["last_day"], day), max(int(c["n"]), int(n)), why, sug, time.time(), c["id"]))


def pending(user_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    rows = _run("SELECT id, source, label, why, suggested, first_day, last_day, n FROM candidates WHERE user_id=? AND state='pending' "
                "ORDER BY last_day DESC LIMIT ?", (user_id, int(limit)), many=True)
    for r in rows:
        r["suggested"] = json.loads(r["suggested"])
    return rows


def get(user_id: str, cid: str) -> Optional[Dict[str, Any]]:
    r = _run("SELECT * FROM candidates WHERE id=? AND user_id=?", (cid, user_id), many=True)
    return r[0] if r else None


def link(user_id: str, cid: str, person_id: int) -> None:
    row = get(user_id, cid)
    if not row:
        return
    _run("INSERT INTO links (user_id,key_hash,person_id,created) VALUES (?,?,?,?) ON CONFLICT(user_id,key_hash) DO UPDATE SET person_id=excluded.person_id",
         (user_id, row["key_hash"], int(person_id), time.time()))
    _run("UPDATE candidates SET state='linked' WHERE id=?", (cid,))


def dismiss(user_id: str, cid: str) -> None:
    _run("UPDATE candidates SET state='dismissed' WHERE id=? AND user_id=? AND state='pending'", (cid, user_id))


def prune(days: int = 400) -> None:
    _run("DELETE FROM candidates WHERE state='pending' AND updated < ?", (time.time() - days * 86400,))
    _run("DELETE FROM summaries WHERE updated < ?", (time.time() - days * 86400,))


def cursor(user_id: str, source: str) -> Optional[str]:
    """The last day (UTC, YYYY-MM-DD) a source was read to the end for this person, or None before the first run."""
    r = _run("SELECT day FROM cursors WHERE user_id=? AND source=?", (user_id, source), many=True)
    return r[0]["day"] if r else None


def set_cursor(user_id: str, source: str, day: str) -> None:
    _run("INSERT INTO cursors (user_id,source,day,updated) VALUES (?,?,?,?) ON CONFLICT(user_id,source) DO UPDATE SET day=excluded.day, updated=excluded.updated",
         (user_id, source, day, time.time()))


def summary(user_id: str, skey: str) -> Optional[Dict[str, Any]]:
    r = _run("SELECT day, inputs_hash, note_hash, state FROM summaries WHERE user_id=? AND skey=?", (user_id, skey), many=True)
    return r[0] if r else None


def set_summary(user_id: str, skey: str, day: str, inputs_hash: str, note_hash: str, state: str) -> None:
    _run("INSERT INTO summaries (user_id,skey,day,inputs_hash,note_hash,state,updated) VALUES (?,?,?,?,?,?,?) "
         "ON CONFLICT(user_id,skey) DO UPDATE SET day=excluded.day, inputs_hash=excluded.inputs_hash, note_hash=excluded.note_hash, "
         "state=excluded.state, updated=excluded.updated", (user_id, skey, day, inputs_hash, note_hash, state, time.time()))



def forget_person(user_id: str, person_id: int, dry_run: bool = True) -> Dict[str, int]:
    """Everything this store holds that points at ONE contact, when that contact is forgotten for good: the decisions that map an
    address hash to them (`links`), the candidates those decisions came from, the day summaries of those addresses (their
    key ends with the same hash), and their id inside the other candidates' suggestions. Counts only; `dry_run` writes nothing."""
    pid = int(person_id)
    hashes = [r["key_hash"] for r in _run("SELECT key_hash FROM links WHERE user_id=? AND person_id=?", (user_id, pid), many=True)]
    counts = {"links": len(hashes), "candidates": 0, "summaries": 0, "suggestions": 0}
    for h in hashes:
        counts["candidates"] += len(_run("SELECT id FROM candidates WHERE user_id=? AND key_hash=?", (user_id, h), many=True))
        counts["summaries"] += len(_run("SELECT skey FROM summaries WHERE user_id=? AND skey LIKE ?", (user_id, "%:" + h), many=True))
    touched = []
    for r in _run("SELECT id, suggested FROM candidates WHERE user_id=?", (user_id,), many=True):
        try:
            sug = [int(x) for x in json.loads(r["suggested"] or "[]")]
        except (ValueError, TypeError):
            continue
        if pid in sug:
            touched.append((r["id"], json.dumps([x for x in sug if x != pid])))
    counts["suggestions"] = len(touched)
    if dry_run:
        return counts
    for h in hashes:
        _run("DELETE FROM summaries WHERE user_id=? AND skey LIKE ?", (user_id, "%:" + h))
        _run("DELETE FROM candidates WHERE user_id=? AND key_hash=?", (user_id, h))
    _run("DELETE FROM links WHERE user_id=? AND person_id=?", (user_id, pid))
    for cid, sug in touched:
        _run("UPDATE candidates SET suggested=? WHERE id=?", (sug, cid))
    return counts
