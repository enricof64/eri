# SPDX-License-Identifier: MPL-2.0
"""SQLite store of scheduled tasks and of their runs (`SCHEDULES_STORE`,
default `/data/schedules.sqlite`).

The scheduler never runs a task twice for the same slot: a due slot is
CLAIMED with a conditional update (`next_run` moves to the following slot
only if it still holds the value that was read) and a run row is written in
the same transaction, before anything executes. A run is then started with
another conditional update (`queued` -> `running`). After a crash the run is
left `running`, `recover()` marks it `interrupted`, and `next_run` already
points to the future: nothing fires again.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from brain_core import sqlite_migrate as _sqlite_migrate

RUN_STATUSES = ("queued", "running", "ok", "failed", "interrupted", "missed", "skipped")

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, prompt TEXT NOT NULL,
  spec TEXT NOT NULL, cron TEXT NOT NULL, agent_id TEXT, conversation_id TEXT,
  notify TEXT NOT NULL DEFAULT 'always', max_runtime_s REAL NOT NULL DEFAULT 300,
  enabled INTEGER NOT NULL DEFAULT 1, next_run REAL, last_run_at REAL, last_status TEXT,
  last_error TEXT, last_result TEXT, principal TEXT NOT NULL, created_at REAL NOT NULL,
  updated_at REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS schedule_runs (
  id TEXT PRIMARY KEY, schedule_id TEXT NOT NULL, owner TEXT NOT NULL, trigger TEXT NOT NULL,
  status TEXT NOT NULL, scheduled_for REAL, created REAL NOT NULL, started REAL, finished REAL,
  conversation_id TEXT, message_id TEXT, result TEXT, error TEXT, notified INTEGER,
  steps INTEGER, tools TEXT, model TEXT)""",
    "CREATE INDEX IF NOT EXISTS schedule_runs_sched ON schedule_runs (schedule_id, created)",
    "CREATE INDEX IF NOT EXISTS schedules_due ON schedules (enabled, next_run)",
    # SPEC §424: per schedule and check, what has been seen (ids and times only, never content)
    """CREATE TABLE IF NOT EXISTS schedule_cursors (
  schedule_id TEXT NOT NULL, check_id TEXT NOT NULL, cursor TEXT, seen_ids TEXT, updated REAL,
  PRIMARY KEY (schedule_id, check_id))""",
    # SPEC §899: one row per mail sent by a job, for the daily caps (no address, no body)
    """CREATE TABLE IF NOT EXISTS schedule_mail_log (
  person TEXT NOT NULL, schedule_id TEXT NOT NULL, sent_at REAL NOT NULL)""",
]


# Columns added after the first release (SPEC §54.5, design §2.5/§5), in
# place on open. NULL `space_id` = the personal space of `owner`, as before.
# In a work space `owner` is the work scope and `run_as` the member whose
# membership each run checks again; `project_id` a brain project of the
# space; `trigger` is `cron` (event triggers arrive with Phase 3).
# `kind` defaults to 'task' for backward compatibility; `template` is JSON
# (for routines, SPEC §3).
_ADDED = (("space_id", "TEXT"), ("project_id", "TEXT"), ("trigger", "TEXT NOT NULL DEFAULT 'cron'"),
          ("run_as", "TEXT"), ("kind", "TEXT NOT NULL DEFAULT 'task'"), ("template", "TEXT"),
          # SPEC §424 (checks before the model); NULL / 0 = today's behaviour
          ("checks", "TEXT"), ("model_override", "TEXT"), ("failures", "INTEGER NOT NULL DEFAULT 0"),
          ("backoff_until", "REAL"), ("last_checked_at", "REAL"), ("quiet_streak", "INTEGER NOT NULL DEFAULT 0"))
_ADDED_RUNS = (("tokens", "INTEGER"), ("checks_result", "TEXT"))
_STEP_COLUMNS = [(_ADDED, _ADDED_RUNS)]
# SPEC §876 (delivery per schedule, per-sink outcome of a run); NULL = today's behaviour
_STEP_COLUMNS.append(((("delivery", "TEXT"),), (("delivery", "TEXT"),)))
# SPEC §880 (capability class of the job: read | inbox | propose; what an `inbox` run did, JSON already encoded)
_STEP_COLUMNS.append(((("capability", "TEXT"),), (("actions", "TEXT"),)))
# SPEC §899 (mail delivery: the stored recipients and the ones a rejection switched off, both JSON lists)
_STEP_COLUMNS.append(((("mail_to", "TEXT"), ("mail_off", "TEXT")), ()))
# Phase 7 of the unified schedules (cost of a crew run): JSON `{max_steps, token_cap}`; NULL = the server's own caps
_STEP_COLUMNS.append(((("budget", "TEXT"),), ()))

# The two tables of the system rows (`system_rows.py`) live in this same file, so they share its version.
SYSTEM_DDL = [
    """CREATE TABLE IF NOT EXISTS system_rows (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, job TEXT NOT NULL, slot TEXT NOT NULL, tz TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, spec TEXT, spec_hash TEXT, next_run REAL, last_run_at REAL,
  last_status TEXT, last_detail TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL,
  UNIQUE (owner, job, slot))""",
    """CREATE TABLE IF NOT EXISTS system_runs (
  id TEXT PRIMARY KEY, row_id TEXT NOT NULL, owner TEXT NOT NULL, job TEXT NOT NULL, slot TEXT NOT NULL,
  mode TEXT NOT NULL, status TEXT NOT NULL, scheduled_for REAL NOT NULL, created REAL NOT NULL,
  finished REAL, detail TEXT)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS system_runs_slot ON system_runs (row_id, scheduled_for)",
    "CREATE INDEX IF NOT EXISTS system_rows_due ON system_rows (enabled, next_run)",
]


def _columns_step(i: int):
    def run(c: sqlite3.Connection) -> None:
        sched, runs = _STEP_COLUMNS[i]
        for col, decl in sched:
            _sqlite_migrate.add_column(c, "schedules", col, decl)
        for col, decl in runs:
            _sqlite_migrate.add_column(c, "schedule_runs", col, decl)
    return run


MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql=";\n".join(_SCHEMA + SYSTEM_DDL)),
    _sqlite_migrate.Migration(2, "space_checks_columns", fn=_columns_step(0)),
    _sqlite_migrate.Migration(3, "delivery", fn=_columns_step(1)),
    _sqlite_migrate.Migration(4, "capability", fn=_columns_step(2)),
    _sqlite_migrate.Migration(5, "mail", fn=_columns_step(3)),
    _sqlite_migrate.Migration(6, "budget", fn=_columns_step(4)),
]
EXPECT = {
    "schedules": ("id", "owner", "cron", "next_run", "principal") + tuple(c for st in _STEP_COLUMNS for c, _ in st[0]),
    "schedule_runs": ("id", "schedule_id", "status", "created") + tuple(c for st in _STEP_COLUMNS for c, _ in st[1]),
    "schedule_cursors": ("schedule_id", "check_id", "cursor"),
    "schedule_mail_log": ("person", "schedule_id", "sent_at"),
    "system_rows": ("id", "owner", "job", "slot", "next_run"),
    "system_runs": ("id", "row_id", "scheduled_for", "status"),
}


def path() -> str:
    return os.getenv("SCHEDULES_STORE", "/data/schedules.sqlite")


def open_db() -> sqlite3.Connection:
    """The schedules file, at the latest schema (the system rows share it)."""
    return _db()


def _db() -> sqlite3.Connection:
    p = path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, MIGRATIONS, expect=EXPECT)
    return c


def _decode(r: sqlite3.Row) -> Dict[str, Any]:
    d = dict(r)
    for k in ("spec", "principal", "tools", "template"):
        if k in d:
            try:
                d[k] = json.loads(d[k] or ("[]" if k == "tools" else "{}"))
            except ValueError:
                d[k] = [] if k == "tools" else {}
    for k in ("checks", "checks_result", "budget"):  # NULL stays None (SPEC §424)
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                d[k] = None
        elif k in d:
            d[k] = None
    if d.get("delivery"):                            # SPEC §876: a list on a schedule, an object on a run
        try:
            d["delivery"] = json.loads(d["delivery"])
        except ValueError:
            d["delivery"] = None
    elif "delivery" in d:
        d["delivery"] = None
    for k in ("mail_to", "mail_off"):                # SPEC §899: JSON lists, NULL = none
        if k in d:
            try:
                v = json.loads(d[k]) if d[k] else None
            except ValueError:
                v = None
            d[k] = v if isinstance(v, list) else None
    if "enabled" in d:
        d["enabled"] = bool(d["enabled"])
    if "notified" in d and d["notified"] is not None:
        d["notified"] = bool(d["notified"])
    return d


def rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        return [_decode(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def write(sql: str, args: tuple = ()) -> int:
    c = _db()
    try:
        return c.execute(sql, args).rowcount
    finally:
        c.close()


def _enc(fields: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(fields)
    for k in ("spec", "principal", "tools", "template", "checks", "checks_result", "delivery", "mail_to", "mail_off", "budget"):
        if k in out and out[k] is not None and not isinstance(out[k], str):
            out[k] = json.dumps(out[k], ensure_ascii=False)
    for k in ("enabled", "notified"):
        if k in out and isinstance(out[k], bool):
            out[k] = 1 if out[k] else 0
    return out


# ── schedules ───────────────────────────────────────────────────────────────

def get(sid: str) -> Optional[Dict[str, Any]]:
    r = rows("SELECT * FROM schedules WHERE id=?", (sid,))
    return r[0] if r else None


def list_for(owner: str, space_id: Optional[str] = None,
             projects: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The schedules of `owner` in the personal space (`space_id` None), or of
    a work space; `projects`: a project-scoped member sees only theirs.
    Excludes kind='routine' (use routines_for for those)."""
    if space_id is None:
        return rows("SELECT * FROM schedules WHERE owner=? AND space_id IS NULL AND (kind IS NULL OR kind='task') "
                    "ORDER BY created_at", (owner,))
    sql, args = "SELECT * FROM schedules WHERE owner=? AND space_id=? AND (kind IS NULL OR kind='task')", [owner, space_id]
    if projects is not None:
        sql += f" AND project_id IN ({','.join('?' * len(projects)) or 'NULL'})"
        args.extend(projects)
    return rows(sql + " ORDER BY created_at", tuple(args))


def member_rows(person: str, space_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Every row (task or routine) of work spaces that `person` created, i.e. `run_as=person`. Never the rows
    other members created in the same space (SPEC §876: the list of automations is per person)."""
    if space_id is None:
        return rows("SELECT * FROM schedules WHERE run_as=? AND space_id IS NOT NULL ORDER BY created_at", (person,))
    return rows("SELECT * FROM schedules WHERE run_as=? AND space_id=? ORDER BY created_at", (person, space_id))


def count(owner: str, run_as: Optional[str] = None) -> int:
    if run_as is not None:
        return len(rows("SELECT id FROM schedules WHERE owner=? AND run_as=?", (owner, run_as)))
    return len(rows("SELECT id FROM schedules WHERE owner=?", (owner,)))


def routines_for(space_id: str, project_id: str) -> List[Dict[str, Any]]:
    """The routines of a project in a work space."""
    return rows("SELECT * FROM schedules WHERE kind='routine' AND space_id=? AND project_id=? "
                "ORDER BY created_at", (space_id, project_id))


def insert(fields: Dict[str, Any]) -> Dict[str, Any]:
    now = time.time()
    f = _enc({"id": uuid.uuid4().hex[:16], "created_at": now, "updated_at": now, **fields})
    write(f"INSERT INTO schedules ({','.join(f)}) VALUES ({','.join('?' * len(f))})", tuple(f.values()))
    return get(f["id"])  # type: ignore[return-value]


def update(sid: str, fields: Dict[str, Any], touch: bool = True) -> None:
    if not fields:
        return
    f = _enc(fields)
    if touch:
        f["updated_at"] = time.time()
    write(f"UPDATE schedules SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", (*f.values(), sid))


def delete(sid: str) -> bool:
    c = _db()
    try:
        c.execute("BEGIN IMMEDIATE")
        n = c.execute("DELETE FROM schedules WHERE id=?", (sid,)).rowcount
        c.execute("DELETE FROM schedule_cursors WHERE schedule_id=?", (sid,))
        c.execute("DELETE FROM schedule_runs WHERE schedule_id=? AND status='queued'", (sid,))
        c.execute("COMMIT")
        return n == 1
    finally:
        c.close()


def due(now: float) -> List[Dict[str, Any]]:
    return rows("SELECT * FROM schedules WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=? "
                "ORDER BY next_run", (now,))


def next_due() -> Optional[float]:
    r = rows("SELECT MIN(next_run) AS n FROM schedules WHERE enabled=1 AND next_run IS NOT NULL")
    return r[0]["n"] if r else None


def claim(sid: str, expected: float, new_next: Optional[float], status: str,
          now: float, checks_result: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """Atomically move `next_run` from `expected` to `new_next` and write the
    run row (`queued`, or `missed` for a slot too old to run). Returns the run
    id, or None if someone else claimed the slot first."""
    c = _db()
    try:
        c.execute("BEGIN IMMEDIATE")
        n = c.execute("UPDATE schedules SET next_run=? WHERE id=? AND enabled=1 AND next_run=?",
                      (new_next, sid, expected)).rowcount
        if n != 1:
            c.execute("ROLLBACK")
            return None
        owner = c.execute("SELECT owner FROM schedules WHERE id=?", (sid,)).fetchone()[0]
        rid = uuid.uuid4().hex[:16]
        c.execute("INSERT INTO schedule_runs (id, schedule_id, owner, trigger, status, scheduled_for, "
                  "created, finished, checks_result) VALUES (?,?,?,?,?,?,?,?,?)",
                  (rid, sid, owner, "cron", status, expected, now, now if status == "missed" else None,
                   json.dumps(checks_result, ensure_ascii=False) if checks_result else None))
        if status == "missed":
            c.execute("UPDATE schedules SET last_status='missed' WHERE id=?", (sid,))
        c.execute("COMMIT")
        return rid
    except Exception:
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        c.close()


def advance(sid: str, expected: float, new_next: Optional[float],
            fields: Optional[Dict[str, Any]] = None) -> bool:
    """Move `next_run` from `expected` to `new_next` WITHOUT a run row (a quiet check, a skipped overlap, a
    backoff): the same conditional update as `claim`, so the slot is still taken once. `fields` (the schedule's
    `last_checked_at`, `quiet_streak`...) are written in the same statement."""
    f = _enc(fields or {})
    sets = ", ".join(["next_run=?"] + [f"{k}=?" for k in f])
    return write(f"UPDATE schedules SET {sets} WHERE id=? AND enabled=1 AND next_run=?",
                 (new_next, *f.values(), sid, expected)) == 1


# ── cursors (SPEC §424) ─────────────────────────────────────────────────────

def cursor_get(sid: str, check_id: str) -> Dict[str, Any]:
    r = rows("SELECT cursor, seen_ids FROM schedule_cursors WHERE schedule_id=? AND check_id=?", (sid, check_id))
    if not r:
        return {"cursor": None, "seen": []}
    try:
        seen = json.loads(r[0]["seen_ids"] or "[]")
    except ValueError:
        seen = []
    return {"cursor": r[0]["cursor"], "seen": [str(x) for x in seen] if isinstance(seen, list) else []}


def cursor_set(sid: str, check_id: str, cursor: Optional[str], seen: List[str]) -> None:
    write("INSERT INTO schedule_cursors (schedule_id, check_id, cursor, seen_ids, updated) VALUES (?,?,?,?,?) "
          "ON CONFLICT(schedule_id, check_id) DO UPDATE SET cursor=excluded.cursor, seen_ids=excluded.seen_ids, "
          "updated=excluded.updated", (sid, check_id, cursor, json.dumps(seen[-500:]), time.time()))


def runs_since(owner: str, since: float, trigger: str = "cron") -> int:
    r = rows("SELECT COUNT(*) AS n FROM schedule_runs WHERE owner=? AND trigger=? AND created>=? "
             "AND status NOT IN ('missed')", (owner, trigger, since))
    return int(r[0]["n"]) if r else 0


# ── runs ────────────────────────────────────────────────────────────────────

def add_manual_run(sid: str, owner: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Queue a «run now»; refused (None, open run) while one is open."""
    c = _db()
    try:
        c.execute("BEGIN IMMEDIATE")
        r = c.execute("SELECT * FROM schedule_runs WHERE schedule_id=? AND status IN ('queued','running')",
                      (sid,)).fetchone()
        if r is not None:
            c.execute("ROLLBACK")
            return None, _decode(r)
        rid = uuid.uuid4().hex[:16]
        now = time.time()
        c.execute("INSERT INTO schedule_runs (id, schedule_id, owner, trigger, status, scheduled_for, "
                  "created) VALUES (?,?,?,?,?,?,?)", (rid, sid, owner, "manual", "queued", now, now))
        c.execute("COMMIT")
        return rid, None
    finally:
        c.close()


def get_run(rid: str) -> Optional[Dict[str, Any]]:
    r = rows("SELECT * FROM schedule_runs WHERE id=?", (rid,))
    return r[0] if r else None


def runs_for(sid: str, limit: int) -> List[Dict[str, Any]]:
    return rows("SELECT * FROM schedule_runs WHERE schedule_id=? ORDER BY created DESC LIMIT ?",
                (sid, limit))


def queued() -> List[Dict[str, Any]]:
    return rows("SELECT * FROM schedule_runs WHERE status='queued' ORDER BY created")


def start_run(rid: str, now: float) -> bool:
    return write("UPDATE schedule_runs SET status='running', started=? WHERE id=? AND status='queued'",
                 (now, rid)) == 1


def update_run(rid: str, fields: Dict[str, Any]) -> None:
    f = _enc(fields)
    write(f"UPDATE schedule_runs SET {', '.join(f'{k}=?' for k in f)} WHERE id=?", (*f.values(), rid))


def open_runs(sid: str) -> int:
    return len(rows("SELECT id FROM schedule_runs WHERE schedule_id=? AND status IN ('queued','running')",
                    (sid,)))


def prune(keep: int = 50) -> None:
    """Keep the last `keep` finished runs per schedule."""
    write("DELETE FROM schedule_runs WHERE status NOT IN ('queued','running') AND id IN ("
          "SELECT id FROM (SELECT id, ROW_NUMBER() OVER (PARTITION BY schedule_id ORDER BY created DESC) "
          "AS rn FROM schedule_runs) WHERE rn>?)", (keep,))
