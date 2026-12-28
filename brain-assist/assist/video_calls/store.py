# SPDX-License-Identifier: MPL-2.0
"""SQLite store of the video calls. NEVER holds an E2EE key, a name in the audit, or a password (only its scrypt hash).

`video_calls`   one row per call; `guest_gen` is bumped by a rotation; `joins` counts LiveKit tokens issued to guests.
`video_lobby`   waiting guests (a display name the host needs in order to decide); deleted with the call's retention.
`video_audit`   one row per event: owner, call, event code, time. Counts only: no names, no addresses.
`video_recordings`  one row per recording the HOST started (state `recording` -> `stopped` -> `processing` -> `done`|`failed`);
                holds ids and times only, never audio or text (those live in the `calls` raw stores, slice 2).
`video_meta`    the global kill switch.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

from . import settings

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS video_calls (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', created REAL NOT NULL, expires REAL NOT NULL,
  e2ee INTEGER NOT NULL DEFAULT 1, pw_hash TEXT, lobby INTEGER NOT NULL DEFAULT 0, recording TEXT NOT NULL DEFAULT 'off',
  rec_indicator INTEGER NOT NULL DEFAULT 1, contact_ref TEXT NOT NULL DEFAULT '', guest_gen INTEGER NOT NULL DEFAULT 0,
  max_participants INTEGER NOT NULL, joins INTEGER NOT NULL DEFAULT 0, room_ready INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'active', ended REAL)""",
    "CREATE INDEX IF NOT EXISTS video_calls_owner ON video_calls (owner, state, expires)",
    """CREATE TABLE IF NOT EXISTS video_lobby (
  wait_id TEXT PRIMARY KEY, call_id TEXT NOT NULL, name TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
  created REAL NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS video_lobby_call ON video_lobby (call_id, status)",
    """CREATE TABLE IF NOT EXISTS video_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, owner TEXT NOT NULL, call_id TEXT, event TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS video_audit_owner ON video_audit (owner, ts)",
    """CREATE TABLE IF NOT EXISTS video_recordings (
  id TEXT PRIMARY KEY, call_id TEXT NOT NULL, state TEXT NOT NULL, started REAL NOT NULL, stopped REAL,
  audio_purge_at REAL, tracks INTEGER NOT NULL DEFAULT 0)""",
    "CREATE INDEX IF NOT EXISTS video_recordings_call ON video_recordings (call_id, state)",
    "CREATE TABLE IF NOT EXISTS video_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL)",
]
_LOCK = threading.Lock()


def _db() -> sqlite3.Connection:
    p = settings.store_path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    for ddl in _SCHEMA:
        c.execute(ddl)
    return c


def q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _LOCK:
        c = _db()
        try:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()


def x(sql: str, args: tuple = ()) -> int:
    with _LOCK:
        c = _db()
        try:
            return c.execute(sql, args).rowcount
        finally:
            c.close()


def audit(owner: str, event: str, call_id: Optional[str] = None, now: Optional[float] = None) -> None:
    x("INSERT INTO video_audit (ts, owner, call_id, event) VALUES (?,?,?,?)", (now or time.time(), owner, call_id, event))


def audit_counts(owner: str, since: float = 0.0) -> Dict[str, int]:
    rows = q("SELECT event, COUNT(*) AS n FROM video_audit WHERE owner=? AND ts>=? GROUP BY event", (owner, since))
    return {r["event"]: r["n"] for r in rows}


def killed() -> bool:
    r = q("SELECT v FROM video_meta WHERE k='killed'")
    return bool(r) and r[0]["v"] == "1"


def set_killed(value: bool) -> None:
    x("INSERT INTO video_meta (k, v) VALUES ('killed', ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", ("1" if value else "0",))


def get(call_id: str) -> Optional[Dict[str, Any]]:
    r = q("SELECT * FROM video_calls WHERE id=?", (call_id,))
    return r[0] if r else None


def alive(row: Optional[Dict[str, Any]], now: Optional[float] = None) -> bool:
    return bool(row) and row["state"] == "active" and row["expires"] > (now or time.time())
