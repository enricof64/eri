# SPDX-License-Identifier: MPL-2.0
"""What the proactivity about people remembers (roadmap C3): sqlite in `/data/people-proactive.sqlite`
(`PEOPLE_PROACTIVE_STORE`). **Ids, kinds, dates and states only: never a name, a draft, a commitment's text.** The text of a
proposal lives where every notification does (the inbox of `notify`), and goes with it.

`proposals`: one row per proposal sent (person id, kind, key, local day, state `sent` | `dismissed` | `snoozed`).
`suppress`: a key and the first day it may come back; written when a proposal goes out (the cooldown), moved by a dismissal (a
longer one) or a snooze, so a dismissal is remembered. The day counter is the rows of that local day.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    person_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    day TEXT NOT NULL,
    state TEXT NOT NULL,
    notification_id TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pp_user_day ON proposals(user_id, day);
CREATE TABLE IF NOT EXISTS suppress (
    user_id TEXT NOT NULL,
    key TEXT NOT NULL,
    until TEXT NOT NULL,
    PRIMARY KEY (user_id, key)
);
"""
_LOCK = threading.Lock()
_READY: set = set()
STATES = ("sent", "dismissed", "snoozed")


def path() -> str:
    return os.getenv("PEOPLE_PROACTIVE_STORE", "/data/people-proactive.sqlite")


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10)
    c.row_factory = sqlite3.Row
    if p not in _READY:
        c.executescript(_SCHEMA)
        _READY.add(p)
    return c


def _run(sql: str, args: tuple = (), many: bool = False) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _db()
        try:
            cur = c.execute(sql, args)
            rows = [dict(r) for r in cur.fetchall()] if many else []
            c.commit()
            return rows
        finally:
            c.close()


def reset() -> None:
    _READY.clear()


def sent_on(user_id: str, day: str) -> int:
    r = _run("SELECT COUNT(*) AS n FROM proposals WHERE user_id = ? AND day = ?", (user_id, day), many=True)
    return int(r[0]["n"])


def suppressed(user_id: str) -> Dict[str, str]:
    return {r["key"]: r["until"] for r in _run("SELECT key, until FROM suppress WHERE user_id = ?", (user_id,), many=True)}


def record(user_id: str, person_id: int, kind: str, key: str, day: str, until: str, notification_id: str = "") -> str:
    pid = uuid.uuid4().hex[:16]
    _run("INSERT INTO proposals (id, user_id, person_id, kind, key, day, state, notification_id, created) VALUES (?,?,?,?,?,?,?,?,?)",
         (pid, user_id, int(person_id), kind, key, day, "sent", notification_id, time.time()))
    suppress(user_id, key, until)
    return pid


def suppress(user_id: str, key: str, until: str) -> None:
    _run("INSERT INTO suppress (user_id, key, until) VALUES (?,?,?) "
         "ON CONFLICT(user_id, key) DO UPDATE SET until = excluded.until", (user_id, key, until))


def get(user_id: str, pid: str) -> Optional[Dict[str, Any]]:
    r = _run("SELECT * FROM proposals WHERE id = ? AND user_id = ?", (pid, user_id), many=True)
    return r[0] if r else None


def set_state(user_id: str, pid: str, state: str) -> None:
    if state not in STATES:
        raise ValueError("state")
    _run("UPDATE proposals SET state = ? WHERE id = ? AND user_id = ?", (state, pid, user_id))


def recent(user_id: str, limit: int = 30) -> List[Dict[str, Any]]:
    return _run("SELECT id, person_id, kind, day, state, notification_id FROM proposals WHERE user_id = ? ORDER BY created DESC LIMIT ?",
                (user_id, int(limit)), many=True)


def prune(older_than_days: int = 400) -> None:
    cut = time.time() - older_than_days * 86400
    _run("DELETE FROM proposals WHERE created < ?", (cut,))
    _run("DELETE FROM suppress WHERE until < date('now', '-30 days')")
