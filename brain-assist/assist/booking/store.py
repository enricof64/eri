# SPDX-License-Identifier: MPL-2.0
"""SQLite store of ERI Booking (`/data/booking.sqlite`, WAL, `secure_delete`). The only SQL of the feature.

Every table that holds a person's data carries `owner` (the person's id, lower case), the column the GDPR sweep of
`erase.py` looks for. Times are integer epoch seconds in UTC; a weekly window is `HH:MM` text plus the schedule's IANA
zone. The visitor's name, email, note and answers are the only personal data of a visitor: they are set to NULL by
the retention purge, the rest of the row stays for statistics.

Synchronous on purpose: brain-assist runs as ONE process on one event loop, so a transaction must contain no `await`
(`service.py` keeps to that). A connection is opened per call, like the other stores.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence

from . import settings

LIVE = ("pending", "confirming", "confirmed")          # statuses that hold a time slot
TERMINAL = ("declined", "cancelled", "failed", "expired")

MIGRATIONS = [
    (1, """
CREATE TABLE profile (
  owner TEXT PRIMARY KEY,
  handle TEXT NOT NULL UNIQUE,
  display_name TEXT NOT NULL DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 0,
  write_cal_owner TEXT NOT NULL DEFAULT '',
  write_cal_name TEXT NOT NULL DEFAULT '',
  pii_days INTEGER,
  max_pending INTEGER,
  created INTEGER NOT NULL
);
CREATE TABLE schedule (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  name TEXT NOT NULL,
  tz TEXT NOT NULL,
  weekly TEXT NOT NULL,
  created INTEGER NOT NULL
);
CREATE INDEX ix_schedule_owner ON schedule(owner);
CREATE TABLE schedule_override (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  owner TEXT NOT NULL,
  schedule_id TEXT NOT NULL,
  day TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('replace','extra')),
  windows TEXT NOT NULL,
  UNIQUE (schedule_id, day, kind)
);
CREATE TABLE event_type (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  slug TEXT NOT NULL,
  title TEXT NOT NULL,
  description TEXT NOT NULL DEFAULT '',
  duration_min INTEGER NOT NULL,
  schedule_id TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'public' CHECK (visibility IN ('public','secret')),
  active INTEGER NOT NULL DEFAULT 1,
  buffer_before INTEGER NOT NULL DEFAULT 0,
  buffer_after INTEGER NOT NULL DEFAULT 0,
  min_notice_min INTEGER NOT NULL DEFAULT 240,
  horizon_days INTEGER NOT NULL DEFAULT 30,
  step_min INTEGER NOT NULL DEFAULT 30,
  max_per_day INTEGER,
  confirm_mode TEXT NOT NULL DEFAULT 'manual' CHECK (confirm_mode IN ('auto','manual')),
  location_text TEXT NOT NULL DEFAULT '',
  questions TEXT NOT NULL DEFAULT '[]',
  busy_json TEXT,
  include_shared INTEGER NOT NULL DEFAULT 0,
  write_cal_owner TEXT NOT NULL DEFAULT '',
  write_cal_name TEXT NOT NULL DEFAULT '',
  sender_account TEXT NOT NULL DEFAULT '',
  title_mode TEXT NOT NULL DEFAULT 'named' CHECK (title_mode IN ('named','generic')),
  created INTEGER NOT NULL,
  UNIQUE (owner, slug)
);
CREATE INDEX ix_type_owner ON event_type(owner);
CREATE TABLE invite (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  event_type_id TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  label TEXT NOT NULL DEFAULT '',
  expires_utc INTEGER,
  max_uses INTEGER NOT NULL DEFAULT 1,
  uses INTEGER NOT NULL DEFAULT 0,
  created INTEGER NOT NULL
);
CREATE TABLE booking (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  event_type_id TEXT NOT NULL,
  public_id TEXT NOT NULL UNIQUE,
  manage_hash TEXT NOT NULL UNIQUE,
  manage_token TEXT,
  start_utc INTEGER NOT NULL,
  end_utc INTEGER NOT NULL,
  block_start_utc INTEGER NOT NULL,
  block_end_utc INTEGER NOT NULL,
  status TEXT NOT NULL,
  visitor_name TEXT,
  visitor_email TEXT,
  visitor_note TEXT,
  answers TEXT,
  visitor_tz TEXT NOT NULL DEFAULT 'UTC',
  lang TEXT NOT NULL DEFAULT 'en',
  caldav_uid TEXT NOT NULL DEFAULT '',
  caldav_cal_owner TEXT NOT NULL DEFAULT '',
  caldav_cal_name TEXT NOT NULL DEFAULT '',
  ics_sequence INTEGER NOT NULL DEFAULT 0,
  reschedules INTEGER NOT NULL DEFAULT 0,
  idem_key TEXT UNIQUE,
  invite_id TEXT,
  ip_hash TEXT,
  created INTEGER NOT NULL,
  decided INTEGER,
  cancel_reason TEXT NOT NULL DEFAULT '',
  purge_after_utc INTEGER
);
CREATE INDEX ix_booking_owner_start ON booking(owner, start_utc);
CREATE UNIQUE INDEX ux_booking_slot ON booking(owner, start_utc) WHERE status IN ('pending','confirming','confirmed');
CREATE TABLE hold (
  id TEXT PRIMARY KEY,
  owner TEXT NOT NULL,
  start_utc INTEGER NOT NULL,
  end_utc INTEGER NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  created INTEGER NOT NULL
);
CREATE TABLE audit (
  ts INTEGER NOT NULL,
  owner TEXT NOT NULL,
  booking_id TEXT NOT NULL DEFAULT '',
  event TEXT NOT NULL
);
CREATE TABLE mail_log (
  ts INTEGER NOT NULL,
  owner TEXT NOT NULL,
  booking_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  to_hash TEXT NOT NULL,
  ok INTEGER NOT NULL,
  UNIQUE (booking_id, kind)
);
CREATE INDEX ix_mail_log_ts ON mail_log(ts);
CREATE TABLE pow_used (
  id TEXT PRIMARY KEY,
  exp INTEGER NOT NULL
);
CREATE TABLE meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
)
"""),
]


def now() -> int:
    return int(time.time())


def connect() -> sqlite3.Connection:
    path = settings.store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    c = sqlite3.connect(path, timeout=5, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA secure_delete=ON")
    c.execute("PRAGMA foreign_keys=OFF")
    ver = c.execute("PRAGMA user_version").fetchone()[0]
    for v, sql in MIGRATIONS:
        if v > ver:
            try:
                c.execute("BEGIN IMMEDIATE")
                if v > c.execute("PRAGMA user_version").fetchone()[0]:
                    for stmt in [s for s in sql.split(";\n") if s.strip()]:
                        c.execute(stmt)
                    c.execute(f"PRAGMA user_version = {int(v)}")
                c.execute("COMMIT")
            except sqlite3.Error:
                c.execute("ROLLBACK")
                raise
    return c


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    c = connect()
    try:
        yield c
    finally:
        c.close()


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """A write transaction (`BEGIN IMMEDIATE`). The body must be synchronous: no `await` inside."""
    c = connect()
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        c.execute("COMMIT")
    finally:
        c.close()


def rows(sql: str, args: Sequence[Any] = ()) -> List[sqlite3.Row]:
    with db() as c:
        return c.execute(sql, args).fetchall()


def one(sql: str, args: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
    with db() as c:
        return c.execute(sql, args).fetchone()


def run(sql: str, args: Sequence[Any] = ()) -> int:
    with db() as c:
        return c.execute(sql, args).rowcount


def new_id(prefix: str = "") -> str:
    return prefix + secrets.token_hex(8)


def new_token() -> str:
    """128 random bits as 32 hex characters: a manage token, an invite token, a secret slug."""
    return secrets.token_hex(16)


def hash_token(tok: str) -> str:
    return hashlib.sha256((tok or "").encode()).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest((a or "").encode(), (b or "").encode())


def salt() -> bytes:
    """A per-installation random value, so a stored hash of an address or a mail recipient cannot be looked up."""
    with db() as c:
        r = c.execute("SELECT value FROM meta WHERE key='salt'").fetchone()
        if r:
            return bytes.fromhex(r["value"])
        s = secrets.token_hex(32)
        c.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('salt', ?)", (s,))
        return bytes.fromhex(c.execute("SELECT value FROM meta WHERE key='salt'").fetchone()["value"])


def salted(text: str) -> str:
    return hmac.new(salt(), (text or "").strip().lower().encode(), "sha256").hexdigest()[:32]


def audit(owner: str, booking_id: str, event: str) -> None:
    """Ids and event names only: no visitor data ever goes here."""
    run("INSERT INTO audit(ts, owner, booking_id, event) VALUES(?,?,?,?)", (now(), owner, booking_id or "", event))


def json_dumps(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(",", ":"))


def loads(text: Optional[str], default: Any) -> Any:
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default
