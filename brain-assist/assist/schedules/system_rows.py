# SPDX-License-Identifier: MPL-2.0
"""Exact-time rows for the system jobs (SPEC §890): `briefing` and `news-digest` per person.

Today these two run from the host cron on a 15-minute tick, so a message
arrives up to 15 minutes after the time the person chose, and a briefing time
after the last tick (10:45) never fires at all. This module is the ENGINE that
will replace the tick: one row per person and slot, `next_run` computed from
the person's own preferences, claimed before anything runs.

What it is NOT, on purpose (phase 4 of docs/design/2026-12-11-unified-schedules-v2.md):
- it does not call the job handlers. The dispatcher installed by default only
  RECORDS the due slot; phase 5 installs `builtin_dispatcher` (shadow, then live);
- it does not touch the host cron, `jobs_state.json` or the `schedules` table
  (the user scheduler's `due()` does not filter by kind, a row of ours there
  would be run as an agent prompt): own tables, same SQLite file;
- it does nothing unless `SYSTEM_JOBS_MODE` is `tick` or `exact`.

Rows are keyed `(owner, job, slot)`; the time, days and on/off are read from
the SAME settings the handlers read (Settings > Notifications / Agenda / News),
so those pages stay the source of truth. A hash of what was read is stored;
when it changes the next run is recomputed, otherwise it is left alone (a due
but unclaimed slot must never be pushed away by a reconcile).

Claim-before-run: the slot is claimed with a conditional update of `next_run`
and the run row is written in the same transaction; a UNIQUE index on
`(row, slot)` backs it up. After a crash the run is left `running`,
`recover()` marks it `interrupted` and never runs it again.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set
from zoneinfo import ZoneInfo

from .. import workers
from .cron import DAY_KEYS, Cron, CronError, to_cron
from .store import path as store_path   # not `from . import store`: that is an edge to the package (import-cycle ratchet)
from .. import instance as _inst

log = logging.getLogger("brain-assist.system-jobs")

MODES = ("off", "tick", "exact")
RUN_STATUSES = ("running", "recorded", "ok", "failed", "interrupted", "missed")
ALL_DAYS = (0, 1, 2, 3, 4, 5, 6)            # 0 = Monday, as in the Agenda preferences (cron.py uses 0 = Sunday)


def mode() -> str:
    """`off` (default: no worker, no rows, the API answers 503), `tick` (every 15 minutes, like the host cron, the
    handler's own due test decides) or `exact` (the person's own minute). Anything else is `off`."""
    v = _inst.getenv("SYSTEM_JOBS_MODE", "off").strip().lower()
    return v if v in MODES else "off"


def enabled() -> bool:
    return mode() != "off"


def grace_s() -> float:
    try:
        return max(0.0, float(os.getenv("SYSTEM_JOBS_GRACE_S", "") or os.getenv("SCHEDULES_MISFIRE_GRACE_S", "3600")))
    except ValueError:
        return 3600.0


def default_tz() -> str:
    """The zone the handlers compare in (`jobs._now()`): there is no per-person zone in the product yet."""
    from ..config import settings
    return settings().timezone


# ── registry of builtin jobs ────────────────────────────────────────────────

@dataclass(frozen=True)
class Slot:
    enabled: bool
    time: str                               # HH:MM, local
    days: tuple                             # 0 = Monday


@dataclass(frozen=True)
class Context:
    """Who the handlers would send to, computed once per pass (never per row)."""
    briefing: Set[str]
    news: Set[str]


@dataclass(frozen=True)
class Builtin:
    name: str                               # the job's name in `jobs.JOBS`
    tick_cron: str                          # what the host crontab does today (documentation + `tick` mode)
    slots: tuple                            # slot keys of a person
    resolve: Callable[[str, str, Context], Optional[Slot]]
    call: Callable[..., Awaitable[Dict[str, Any]]]


def _context() -> Context:
    from .. import jobs
    from ..news import prefs as news_prefs
    return Context(briefing=set(jobs.briefing_candidates({})), news=set(news_prefs.candidates()))


def _resolve_briefing(uid: str, key: str, ctx: Context) -> Optional[Slot]:
    from .. import notify
    from ..agenda import prefs as agenda_prefs
    if key != "briefing":
        return None
    p = agenda_prefs.get(uid)
    return Slot(uid in ctx.briefing and notify.user_prefs(uid)["briefing_enabled"] is not False,
                p["time"], tuple(p["days"]))


def _resolve_news(uid: str, key: str, ctx: Context) -> Optional[Slot]:
    from ..news import prefs as news_prefs
    ed = key.split(":", 1)[-1]
    if not key.startswith("news:") or ed not in news_prefs.EDITIONS:
        return None
    for e in news_prefs.get(uid)["editions"]:
        if e["key"] == ed:
            return Slot(uid in ctx.news and bool(e["enabled"]), e["time"], ALL_DAYS)
    return None


async def _call_briefing(uid: str, key: str, dry_run: bool) -> Dict[str, Any]:
    """The existing handler, for ONE person, in its normal `scheduled` mode: its own guards (days, sent today, not
    yet, pending retry) stay in force. NEVER `mode=now`: that skips `briefing_sent` and would double-send."""
    from .. import jobs
    if uid not in jobs.briefing_candidates({}):              # re-checked at fire time, not trusted from the row
        return {"status": "ok", "delivered": 0, "detail": "not a recipient"}
    return await jobs.job_briefing({"users": [uid], "mode": "scheduled", "dry_run": dry_run})


async def _call_news(uid: str, key: str, dry_run: bool) -> Dict[str, Any]:
    from ..news import digest
    from ..news import prefs as news_prefs
    if uid not in news_prefs.candidates():
        return {"status": "ok", "delivered": 0, "detail": "not a recipient"}
    return await digest.job_news_digest({"users": [uid], "mode": "scheduled", "dry_run": dry_run})


BUILTINS: Dict[str, Builtin] = {
    "briefing": Builtin("briefing", "*/15 6-10 * * *", ("briefing",), _resolve_briefing, _call_briefing),
    "news-digest": Builtin("news-digest", "*/15 * * * *", ("news:morning", "news:evening"),
                           _resolve_news, _call_news),
}


# ── next-run maths (reuses cron.py: DST gap shifted once, fold fires once) ──

def exact_cron(sl: Slot) -> Optional[str]:
    """The cron of one daily/weekly slot, None when it never runs (off, or no day)."""
    if not sl.enabled or not sl.days:
        return None
    days = sorted(set(sl.days))
    if days == list(ALL_DAYS):
        return to_cron({"kind": "daily", "time": sl.time})
    return to_cron({"kind": "weekly", "days": [DAY_KEYS[d] for d in days], "time": sl.time})


def next_run_for(job: str, sl: Slot, tz: str, after: float, md: Optional[str] = None) -> Optional[float]:
    md = md or mode()
    try:
        if not sl.enabled:
            return None
        expr = BUILTINS[job].tick_cron if md == "tick" else exact_cron(sl)
        return Cron.parse(expr).next_after(after, tz) if expr else None
    except (CronError, ValueError, KeyError):
        return None


def spec_hash(sl: Slot, tz: str, md: str) -> str:
    return hashlib.sha1(json.dumps([sl.enabled, sl.time, sorted(sl.days), tz, md]).encode()).hexdigest()[:16]


# ── store (own tables in the schedules SQLite file) ─────────────────────────

_DDL = [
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


def _db() -> sqlite3.Connection:
    p = store_path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    for ddl in _DDL:
        c.execute(ddl)
    return c


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        out = []
        for r in c.execute(sql, args).fetchall():
            d = dict(r)
            d["enabled"] = bool(d.get("enabled"))
            out.append(d)
        return out
    finally:
        c.close()


def _write(sql: str, args: tuple = ()) -> int:
    c = _db()
    try:
        return c.execute(sql, args).rowcount
    finally:
        c.close()


def list_for(owner: str) -> List[Dict[str, Any]]:
    return _rows("SELECT * FROM system_rows WHERE owner=? ORDER BY job, slot", (owner,))


def get_row(rid: str) -> Optional[Dict[str, Any]]:
    r = _rows("SELECT * FROM system_rows WHERE id=?", (rid,))
    return r[0] if r else None


def runs_for(row_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    return _rows("SELECT * FROM system_runs WHERE row_id=? ORDER BY created DESC LIMIT ?", (row_id, limit))


def due_rows(now: float) -> List[Dict[str, Any]]:
    return _rows("SELECT * FROM system_rows WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=? "
                 "ORDER BY next_run", (now,))


def next_due() -> Optional[float]:
    r = _rows("SELECT MIN(next_run) AS n FROM system_rows WHERE enabled=1 AND next_run IS NOT NULL")
    return r[0]["n"] if r else None


def claim(row_id: str, expected: float, new_next: Optional[float], status: str, now: float, md: str) -> Optional[str]:
    """Move `next_run` from `expected` to `new_next` and write the run row, in one transaction. Returns the run id,
    or None when someone else claimed this slot first (the same shape as `store.claim`)."""
    c = _db()
    try:
        c.execute("BEGIN IMMEDIATE")
        n = c.execute("UPDATE system_rows SET next_run=? WHERE id=? AND enabled=1 AND next_run=?",
                      (new_next, row_id, expected)).rowcount
        if n != 1:
            c.execute("ROLLBACK")
            return None
        o, j, s = c.execute("SELECT owner, job, slot FROM system_rows WHERE id=?", (row_id,)).fetchone()
        rid = uuid.uuid4().hex[:16]
        c.execute("INSERT INTO system_runs (id,row_id,owner,job,slot,mode,status,scheduled_for,created,finished) "
                  "VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (rid, row_id, o, j, s, md, status, expected, now, now if status == "missed" else None))
        if status == "missed":
            c.execute("UPDATE system_rows SET last_status='missed', last_run_at=? WHERE id=?", (now, row_id))
        c.execute("COMMIT")
        return rid
    except sqlite3.IntegrityError:           # the UNIQUE (row, slot) index: the slot already has its run
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        return None
    except Exception:
        try:
            c.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        c.close()


def finish(rid: str, row_id: str, status: str, detail: str, now: float) -> None:
    detail = (detail or "")[:300]
    _write("UPDATE system_runs SET status=?, finished=?, detail=? WHERE id=?", (status, now, detail, rid))
    _write("UPDATE system_rows SET last_status=?, last_detail=?, last_run_at=? WHERE id=?",
           (status, detail, now, row_id))


# ── materialising and reconciling rows ──────────────────────────────────────

def _tz_ok(tz: Optional[str]) -> str:
    try:
        ZoneInfo(tz or "")
        return str(tz)
    except Exception:  # noqa: BLE001 - an unknown zone falls back to the server's
        return default_tz()


def ensure_row(owner: str, job: str, slot: str, tz: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The row of (owner, job, slot), created from the person's preferences when absent. Idempotent. None when the
    job or slot is unknown."""
    b = BUILTINS.get(job)
    if b is None or slot not in b.slots:
        return None
    now = time.time()
    _write("INSERT OR IGNORE INTO system_rows (id, owner, job, slot, tz, enabled, created_at, updated_at) "
           "VALUES (?,?,?,?,?,0,?,?)", (uuid.uuid4().hex[:16], owner, job, slot, _tz_ok(tz), now, now))
    r = _rows("SELECT * FROM system_rows WHERE owner=? AND job=? AND slot=?", (owner, job, slot))[0]
    return reconcile_one(r, _context(), now, tz=tz)


def reconcile_one(row: Dict[str, Any], ctx: Context, now: float, tz: Optional[str] = None) -> Dict[str, Any]:
    """Re-read the person's preferences; recompute `next_run` only when what the row was planned from changed (or
    the row has no next run although it should have one: the stale-row fallback)."""
    b = BUILTINS.get(row["job"])
    if b is None:
        return row
    md = mode()
    zone = _tz_ok(tz or row["tz"])
    sl = b.resolve(row["owner"], row["slot"], ctx) or Slot(False, "00:00", ())
    h = spec_hash(sl, zone, md)
    nxt = row.get("next_run")
    if h == row.get("spec_hash") and not (sl.enabled and nxt is None):
        return row
    nxt = next_run_for(row["job"], sl, zone, now, md)
    en = nxt is not None
    _write("UPDATE system_rows SET tz=?, enabled=?, spec=?, spec_hash=?, next_run=?, updated_at=? WHERE id=?",
           (zone, 1 if en else 0, json.dumps({"enabled": sl.enabled, "time": sl.time, "days": sorted(sl.days)}),
            h, nxt, now, row["id"]))
    return get_row(row["id"]) or row


def sync_all(now: float, ctx: Optional[Context] = None) -> int:
    """Create the rows of everyone the handlers would send to and reconcile all of them (a person who turned a job off
    keeps the row, disabled). Returns the number of rows."""
    ctx = ctx or _context()
    for job, b in BUILTINS.items():
        who = ctx.briefing if job == "briefing" else ctx.news
        for uid in who:
            for slot in b.slots:
                ensure_row(uid, job, slot)
    rows = _rows("SELECT * FROM system_rows")
    for r in rows:
        reconcile_one(r, ctx, now)
    return len(rows)


# ── dispatch: the interface a system job handler is called through ──────────

@dataclass(frozen=True)
class Due:
    run_id: str
    row: Dict[str, Any]
    scheduled_for: float
    mode: str
    late_s: float


Dispatcher = Callable[[Due], Awaitable[Dict[str, Any]]]


async def record_only(due: Due) -> Dict[str, Any]:
    """Phase 4 default: the slot is claimed and recorded, NOTHING is called."""
    return {"status": "recorded", "detail": "no dispatcher installed"}


async def call_builtin(job: str, slot: str, uid: str, *, dry_run: bool) -> Dict[str, Any]:
    """The one function that reaches a handler. `dry_run=True` for the shadow run."""
    return await BUILTINS[job].call(uid, slot, dry_run)


def builtin_dispatcher(dry_run: bool = True) -> Dispatcher:
    """For phase 5 (`set_dispatcher(builtin_dispatcher(dry_run=...))`): call the existing handler for the row's person.
    Not installed by anything in phase 4."""
    async def dispatch(due: Due) -> Dict[str, Any]:
        out = await call_builtin(due.row["job"], due.row["slot"], due.row["owner"], dry_run=dry_run)
        return {"status": "ok" if out.get("status") in ("ok", None) else "failed",
                "detail": str(out.get("detail") or out.get("status"))}
    return dispatch


_DISPATCHER: Dispatcher = record_only


def set_dispatcher(fn: Optional[Dispatcher]) -> None:
    global _DISPATCHER
    _DISPATCHER = fn or record_only


# ── the pass ────────────────────────────────────────────────────────────────

async def run_due(now: Optional[float] = None) -> List[str]:
    """Claim and hand over every due slot. Returns the run ids claimed."""
    now = now if now is not None else time.time()
    md = mode()
    if md == "off":
        return []
    out: List[str] = []
    ctx: Optional[Context] = None
    for row in due_rows(now):
        b = BUILTINS.get(row["job"])
        if b is None:
            continue
        ctx = ctx or _context()
        sl = b.resolve(row["owner"], row["slot"], ctx) or Slot(False, "00:00", ())
        fresh = get_row(row["id"]) or row
        if fresh.get("next_run") != row["next_run"]:
            continue
        # a preference changed since the row was planned: recompute instead of firing a slot nobody wants
        if spec_hash(sl, row["tz"], md) != row.get("spec_hash"):
            reconcile_one(row, ctx, now)
            continue
        expected = float(row["next_run"])
        late = now - expected
        nxt = next_run_for(row["job"], sl, row["tz"], now, md)
        status = "missed" if late > grace_s() else "running"
        rid = claim(row["id"], expected, nxt, status, now, md)
        if rid is None:
            continue
        out.append(rid)
        if status == "missed":
            log.warning("system job %s: slot missed by %.0f s", row["job"], late)
            continue
        try:
            res = await _DISPATCHER(Due(rid, row, expected, md, late))
            finish(rid, row["id"], res.get("status") if res.get("status") in RUN_STATUSES else "ok",
                   str(res.get("detail") or ""), time.time())
        except Exception as e:  # noqa: BLE001 - a failing slot must not stop the others
            log.exception("system job %s: dispatch", row["job"])
            finish(rid, row["id"], "failed", type(e).__name__, time.time())
    return out


def recover(now: Optional[float] = None) -> int:
    """At startup: a run left `running` died with the process. It is NOT run again (the handler is idempotent, but
    the cron tick, kept as a fallback, covers the day)."""
    now = now if now is not None else time.time()
    n = 0
    for r in _rows("SELECT * FROM system_runs WHERE status='running'"):
        finish(r["id"], r["row_id"], "interrupted", "process restarted during the run", now)
        n += 1
    return n


# ── worker ──────────────────────────────────────────────────────────────────

_WAKE: Optional[asyncio.Event] = None
_TASK: Optional[asyncio.Task] = None


def wake() -> None:
    if _WAKE is not None:
        _WAKE.set()


async def _worker() -> None:
    while True:
        workers.beat("system-jobs")
        delay = 30.0
        try:
            if enabled():
                now = time.time()
                sync_all(now)
                await run_due(now)
                nd = next_due()
                delay = 30.0 if nd is None else max(0.5, min(30.0, nd - time.time()))
        except Exception:  # noqa: BLE001 - the loop must not die
            log.exception("system jobs")
        assert _WAKE is not None
        _WAKE.clear()
        try:
            await asyncio.wait_for(_WAKE.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass


async def start() -> None:
    """Lifespan: nothing at all unless `SYSTEM_JOBS_MODE` is `tick` or `exact`."""
    global _TASK, _WAKE
    if not enabled():
        return
    try:
        n = recover()
        if n:
            log.warning("system jobs: %d runs recovered after a restart", n)
    except Exception:  # noqa: BLE001
        log.exception("system jobs: recovery")
    if os.getenv("SCHEDULES_WORKER", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    if _TASK is not None and not _TASK.done():
        return
    _WAKE = asyncio.Event()
    _TASK = workers.supervise("system-jobs", _worker, stale_after=300.0)


async def stop() -> None:
    global _TASK
    if _TASK is not None:
        _TASK.cancel()
        try:
            await _TASK
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _TASK = None
