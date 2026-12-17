# SPDX-License-Identifier: MPL-2.0
"""Scheduled ERI Code sessions (SPEC §803): a person schedules a task («in 30
minutes», daily, weekly) and the server starts an ERI Code session for it at
the time, then notifies the outcome through the normal notification pipeline.

Off by default (`CODE_SCHEDULES=1`). Own SQLite file (`CODE_SCHEDULES_STORE`),
so no existing table changes. The scheduling maths is `schedules.cron`; the
session is the ordinary `service.create`, so the runner's policy, budgets and
audit apply unchanged. Guard rails, all enforced here and not by the client:

- every run starts in **Plan** (read-only, the most restrictive code mode):
  never Classic's server writes, never Semi-auto / Full-auto / Bypass;
- **local models only**: a scheduled run has nobody to approve a cloud call
  and may read private data, so a paid (cloud) model is refused at creation
  and again at run time;
- per-person cap of active schedules, minimum gap between two runs, one run
  per schedule at a time (an overlapping slot is recorded `skipped`), a global
  concurrency cap, a wall-clock limit per run (the session is aborted);
- nothing STARTS inside the freeze window (`CODE_SCHEDULES_FREEZE=HH:MM-HH:MM`,
  schedule timezone); what was due waits for its end, and a slot older than the
  grace period is recorded `missed` instead of firing late;
- every run is a row (who, when, session, outcome) and a schedule is cancelled,
  never deleted, so the history stays auditable.

Everything time- or session-dependent goes through `now` and the `HOOKS`
callables, so the tests run with a fake clock and no runner.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .. import model_registry, notify, workers
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..schedules.cron import Cron, CronError, min_gap, to_cron
from . import service as svc

log = logging.getLogger("brain-assist.code.scheduled")
router = APIRouter()

CODE_MODE = "plan"            # the only mode a scheduled run may start in
TERMINAL = ("idle", "finished", "error", "denied", "discarded", "deleted")
RUN_ACTIVE = ("queued", "started")


def _truthy(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def enabled() -> bool:
    return _truthy("CODE_SCHEDULES")


def cfg() -> Dict[str, Any]:
    return {"enabled": enabled(),
            "max_per_user": int(_num("CODE_SCHEDULES_MAX", 5)),
            "min_interval": max(900.0, _num("CODE_SCHEDULES_MIN_INTERVAL_S", 900)),   # never below 15 min
            "max_runtime": _num("CODE_SCHEDULES_MAX_RUNTIME_S", 1800),
            "concurrency": max(1, int(_num("CODE_SCHEDULES_CONCURRENCY", 2))),
            "grace": _num("CODE_SCHEDULES_GRACE_S", 6 * 3600),
            "freeze": os.getenv("CODE_SCHEDULES_FREEZE", "").strip(),
            "tz": os.getenv("CODE_SCHEDULES_TZ") or os.getenv("SCHEDULES_TZ") or os.getenv("TZ") or "UTC"}


# ── freeze window ───────────────────────────────────────────────────────────

def _parse_freeze(raw: str) -> Optional[Tuple[int, int]]:
    """«02:00-04:30» -> minutes since midnight (start, end); None when unset or malformed."""
    try:
        a, b = raw.split("-")
        (h1, m1), (h2, m2) = (tuple(int(x) for x in s.strip().split(":")) for s in (a, b))
        s, e = h1 * 60 + m1, h2 * 60 + m2
        return (s, e) if 0 <= s < 1440 and 0 <= e < 1440 and s != e else None
    except (ValueError, AttributeError):
        return None


def freeze_end(now: float, c: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """When the freeze window that contains `now` ends (epoch), else None."""
    c = c or cfg()
    win = _parse_freeze(c["freeze"]) if c["freeze"] else None
    if win is None:
        return None
    zone = ZoneInfo(c["tz"])
    local = datetime.fromtimestamp(now, zone)
    mins = local.hour * 60 + local.minute
    s, e = win
    inside = (s <= mins < e) if s < e else (mins >= s or mins < e)
    if not inside:
        return None
    end_day = local.date() if (s < e or mins < e) else (local.date().fromordinal(local.date().toordinal() + 1))
    end = datetime(end_day.year, end_day.month, end_day.day, e // 60, e % 60, tzinfo=zone)
    return end.timestamp()


# ── store ───────────────────────────────────────────────────────────────────

_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS code_schedules (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL, task TEXT NOT NULL, path TEXT NOT NULL,
  model TEXT, spec TEXT NOT NULL, cron TEXT, status TEXT NOT NULL DEFAULT 'active', next_run REAL,
  max_runtime_s REAL NOT NULL, notify TEXT NOT NULL DEFAULT 'always', principal TEXT NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL, last_run_at REAL, last_status TEXT)""",
    """CREATE TABLE IF NOT EXISTS code_schedule_runs (
  id TEXT PRIMARY KEY, schedule_id TEXT NOT NULL, owner TEXT NOT NULL, status TEXT NOT NULL,
  scheduled_for REAL, created REAL NOT NULL, started REAL, finished REAL, session_id TEXT,
  error TEXT, notified INTEGER)""",
    "CREATE INDEX IF NOT EXISTS code_schedule_runs_s ON code_schedule_runs (schedule_id, created)",
    "CREATE INDEX IF NOT EXISTS code_schedules_due ON code_schedules (status, next_run)",
]


def _db() -> sqlite3.Connection:
    p = os.getenv("CODE_SCHEDULES_STORE", "/data/code_schedules.sqlite")
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=10, isolation_level=None)
    c.row_factory = sqlite3.Row
    for ddl in _SCHEMA:
        c.execute(ddl)
    return c


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        out = []
        for r in c.execute(sql, args).fetchall():
            d = dict(r)
            for k in ("spec", "principal"):
                if k in d:
                    try:
                        d[k] = json.loads(d[k] or "{}")
                    except ValueError:
                        d[k] = {}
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


def get(sid: str) -> Optional[Dict[str, Any]]:
    r = _rows("SELECT * FROM code_schedules WHERE id=?", (sid,))
    return r[0] if r else None


def runs_of(sid: str, limit: int = 20) -> List[Dict[str, Any]]:
    return _rows("SELECT * FROM code_schedule_runs WHERE schedule_id=? ORDER BY created DESC LIMIT ?", (sid, limit))


def _update(sid: str, **f: Any) -> None:
    f["updated_at"] = time.time()
    _write(f"UPDATE code_schedules SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), sid))


def _update_run(rid: str, **f: Any) -> None:
    _write(f"UPDATE code_schedule_runs SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), rid))


# ── the schedule spec ───────────────────────────────────────────────────────

class SpecIn(BaseModel):
    kind: str = Field(..., pattern="^(once|daily|weekly)$")
    in_minutes: Optional[int] = Field(None, ge=1, le=60 * 24 * 30)     # once
    at: Optional[float] = None                                          # once: epoch seconds
    time: Optional[str] = Field(None, max_length=5)                     # daily / weekly HH:MM
    days: Optional[List[str]] = Field(None, max_length=7)               # weekly


def plan_spec(spec: Dict[str, Any], now: float, c: Dict[str, Any]) -> Tuple[Optional[str], float]:
    """(cron or None for a one-shot, first run). ApiError 422 on a bad spec or a too-tight interval."""
    kind = spec.get("kind")
    if kind == "once":
        at = spec.get("at")
        if at is None and spec.get("in_minutes"):
            at = now + int(spec["in_minutes"]) * 60
        if at is None or at < now + 30:
            raise ApiError(422, "code_schedule.invalid", "a one-shot needs `in_minutes` or a future `at`")
        return None, float(at)
    try:
        expr = to_cron({k: v for k, v in spec.items() if v is not None})
        cr = Cron.parse(expr)
    except CronError as e:
        raise ApiError(422, "code_schedule.invalid", str(e))
    nxt = cr.next_after(now, c["tz"])
    if nxt is None:
        raise ApiError(422, "code_schedule.never", "this schedule never runs")
    gap = min_gap(cr, c["tz"], now)
    if gap is not None and gap < c["min_interval"]:
        raise ApiError(422, "code_schedule.too_often",
                       f"runs must be at least {int(c['min_interval'] // 60)} minutes apart")
    return expr, nxt


# ── hooks (replaced by the tests) ───────────────────────────────────────────

async def _local_executor(p: Principal, sch: Dict[str, Any]) -> Tuple[Any, Any]:
    """The executor model, refused when it is a cloud model (private data stays local)."""
    person, scope = model_registry.caller(p)
    try:
        executor, planner = model_registry.resolve_code(person, sch.get("model"), None, scope=scope)
    except model_registry.RegistryError as e:
        raise ApiError(422, "code_schedule.model", str(e))
    if executor.paid or (planner is not None and planner.paid):
        raise ApiError(422, "code_schedule.cloud_model",
                       "a scheduled session runs on local models only (nobody is there to approve a cloud call)")
    return executor, planner


async def _start(p: Principal, sch: Dict[str, Any]) -> str:
    executor, planner = await _local_executor(p, sch)
    out = await svc.create(p, "worktree", sch["task"], sch["path"], None, None, executor, planner, None,
                           sch["name"][:80], code_mode=CODE_MODE)
    return out["id"]


async def _status(sid: str) -> Optional[str]:
    r = svc.row(sid)
    return r["status"] if r else "deleted"


async def _abort(sid: str) -> None:
    await svc.runner("POST", f"/sessions/{sid}/abort")
    svc.update(sid, status="idle")


HOOKS: Dict[str, Callable[..., Awaitable[Any]]] = {"start": _start, "status": _status, "abort": _abort}


# ── notification ────────────────────────────────────────────────────────────

_TEXTS = {
    "ok": {"en": "Scheduled session finished: {name}", "it": "Sessione pianificata conclusa: {name}",
           "fr": "Session planifiée terminée : {name}"},
    "failed": {"en": "Scheduled session failed: {name}", "it": "Sessione pianificata non riuscita: {name}",
               "fr": "Session planifiée échouée : {name}"},
    "timeout": {"en": "time limit reached ({s} s), the session was stopped",
                "it": "tempo scaduto ({s} s), sessione fermata",
                "fr": "délai dépassé ({s} s), session arrêtée"},
    "open": {"en": "Open the session to read the result.", "it": "Apri la sessione per leggere il risultato.",
             "fr": "Ouvrez la session pour lire le résultat."},
}


def _t(key: str, **kw: Any) -> str:
    from ..lang import default_lang
    d = _TEXTS[key]
    return (d.get(default_lang()) or d["en"]).format(**kw)


async def _notify(sch: Dict[str, Any], run_id: str, status: str, error: str = "") -> None:
    policy = sch.get("notify") or "always"
    if policy == "never" or (policy == "failure" and status == "ok"):
        return
    sid = (_rows("SELECT session_id FROM code_schedule_runs WHERE id=?", (run_id,)) or [{}])[0].get("session_id")
    ok = status == "ok"
    payload = {"title": _t("ok" if ok else "failed", name=sch["name"][:80]),
               "body": _t("open") if ok else (error or status),
               "type": "system", "deep_link": f"brain://code/{sid}" if sid else "brain://notifications"}
    try:
        res = await notify.notify(sch["owner"], payload, category="job", source="code_task")
        _update_run(run_id, notified=1 if res.delivered else 0)
    except Exception:  # noqa: BLE001 - the outcome is already recorded
        log.exception("code schedule %s: notification failed", sch["id"])
        _update_run(run_id, notified=0)


def _principal(sch: Dict[str, Any]) -> Principal:
    d = sch.get("principal") or {}
    return Principal(user_id=d.get("user_id") or sch["owner"], scopes=tuple(d.get("scopes") or (sch["owner"],)),
                     token_name=d.get("token_name") or f"code-schedule:{sch['id']}",
                     declared_scope=d.get("declared_scope") or sch["owner"], unrestricted=False,
                     display_name=d.get("display_name") or "")


# ── the scheduler ───────────────────────────────────────────────────────────

async def _finish(run: Dict[str, Any], status: str, now: float, error: str = "") -> None:
    _update_run(run["id"], status=status, finished=now, error=error or None)
    sch = get(run["schedule_id"])
    if sch is None:
        return
    _update(sch["id"], last_run_at=now, last_status=status)
    await _notify(sch, run["id"], status, error)


async def reconcile(now: float) -> None:
    """Close the started runs whose session ended, abort the ones past their time limit."""
    for run in _rows("SELECT * FROM code_schedule_runs WHERE status='started'"):
        sch = get(run["schedule_id"]) or {"max_runtime_s": cfg()["max_runtime"]}
        try:
            st = await HOOKS["status"](run["session_id"])
        except Exception:  # noqa: BLE001
            log.exception("code schedule run %s: status", run["id"])
            continue
        if st in TERMINAL:
            await _finish(run, "failed" if st in ("error", "denied") else "ok", now,
                          f"session {st}" if st in ("error", "denied") else "")
        elif now - float(run["started"] or now) > float(sch["max_runtime_s"]):
            try:
                await HOOKS["abort"](run["session_id"])
            except Exception:  # noqa: BLE001
                log.exception("code schedule run %s: abort", run["id"])
            await _finish(run, "timeout", now, _t("timeout", s=int(sch["max_runtime_s"])))


def _claim(sch: Dict[str, Any], now: float, status: str, error: str = "") -> Optional[str]:
    """Move `next_run` past this slot (conditional) and write the run row. None = someone else claimed it."""
    c = cfg()
    nxt = Cron.parse(sch["cron"]).next_after(max(now, sch["next_run"]), c["tz"]) if sch["cron"] else None
    n = _write("UPDATE code_schedules SET next_run=?, status=?, updated_at=? WHERE id=? AND status='active' AND next_run=?",
               (nxt, "active" if sch["cron"] else "done", now, sch["id"], sch["next_run"]))
    if n != 1:
        return None
    rid = uuid.uuid4().hex
    _write("INSERT INTO code_schedule_runs (id, schedule_id, owner, status, scheduled_for, created, error) VALUES (?,?,?,?,?,?,?)",
           (rid, sch["id"], sch["owner"], status, sch["next_run"], now, error or None))
    return rid


async def tick(now: Optional[float] = None) -> List[str]:
    """One scheduler pass: reconcile, then start what is due. Returns the ids of the runs it started."""
    now = time.time() if now is None else now
    c = cfg()
    await reconcile(now)
    if freeze_end(now, c) is not None:
        return []                                         # nothing STARTS in the freeze window; due work waits
    started: List[str] = []
    active = len(_rows("SELECT id FROM code_schedule_runs WHERE status IN ('queued','started')"))
    for sch in _rows("SELECT * FROM code_schedules WHERE status='active' AND next_run IS NOT NULL AND next_run<=? "
                     "ORDER BY next_run", (now,)):
        if now - sch["next_run"] > c["grace"]:
            rid = _claim(sch, now, "missed", "the slot passed while the server was down or frozen")
            if rid:
                _update_run(rid, finished=now)
            continue
        if _rows("SELECT id FROM code_schedule_runs WHERE schedule_id=? AND status IN ('queued','started')", (sch["id"],)):
            rid = _claim(sch, now, "skipped", "the previous run is still active")
            if rid:
                _update_run(rid, finished=now)
            continue
        if active >= c["concurrency"]:
            continue                                      # stays due: the next pass starts it
        rid = _claim(sch, now, "queued")
        if rid is None:
            continue
        active += 1
        try:
            sid = await HOOKS["start"](_principal(sch), sch)
        except Exception as e:  # noqa: BLE001 - recorded and notified, the scheduler goes on
            msg = (getattr(e, "message", None) or str(e))[:300]
            log.warning("code schedule %s: could not start: %s", sch["id"], msg)
            await _finish({"id": rid, "schedule_id": sch["id"]}, "failed", now, msg)
            active -= 1
            continue
        _update_run(rid, status="started", started=now, session_id=sid)
        _update(sch["id"], last_run_at=now, last_status="started")
        started.append(rid)
    return started


_TASK: Optional[asyncio.Task] = None


async def _worker() -> None:
    while True:
        workers.beat("code-scheduler")
        try:
            await tick()
        except Exception:  # noqa: BLE001 - the scheduler must not die
            log.exception("code scheduler")
        await asyncio.sleep(30)


async def start() -> None:
    global _TASK
    if not enabled() or not _truthy("CODE_SCHEDULES_WORKER", "1"):
        return
    if _TASK is None or _TASK.done():
        _TASK = workers.supervise("code-scheduler", _worker, stale_after=cfg()["max_runtime"] + 180)


async def stop() -> None:
    global _TASK
    if _TASK is not None:
        _TASK.cancel()
        try:
            await _TASK
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
        _TASK = None


# ── API ─────────────────────────────────────────────────────────────────────

class ScheduleIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    task: str = Field(..., min_length=1, max_length=20000)
    path: str = Field(..., min_length=1, max_length=300)       # the project folder (a worktree is made per run)
    schedule: SpecIn
    model: Optional[str] = Field(None, max_length=120)
    notify: str = Field("always", pattern="^(always|failure|never)$")
    max_runtime_s: Optional[float] = Field(None, ge=60, le=6 * 3600)


def _guard(p: Principal) -> Dict[str, Any]:
    c = cfg()
    if not c["enabled"]:
        raise ApiError(503, "code_schedule.disabled", "scheduled ERI Code sessions are off on this server")
    svc.require_code(p)
    svc.personal_only(p)
    return c


def _public(s: Dict[str, Any]) -> Dict[str, Any]:
    keys = ("id", "name", "task", "path", "model", "spec", "cron", "status", "next_run", "max_runtime_s", "notify",
            "created_at", "last_run_at", "last_status")
    return {**{k: s.get(k) for k in keys}, "code_mode": CODE_MODE}


def _own(sid: str, p: Principal) -> Dict[str, Any]:
    s = get(sid)
    if s is None or s["owner"] != p.user_id:
        raise ApiError(404, "code_schedule.not_found", "no such scheduled session")
    return s


@router.post("/v1/code/schedules", status_code=201)
async def create(req: ScheduleIn, p: Principal = Depends(require_principal)):
    c = _guard(p)
    now = time.time()
    if _rows("SELECT COUNT(*) AS n FROM code_schedules WHERE owner=? AND status='active'", (p.user_id,))[0]["n"] >= c["max_per_user"]:
        raise ApiError(409, "code_schedule.too_many", f"at most {c['max_per_user']} active scheduled sessions")
    cron, first = plan_spec(req.schedule.model_dump(exclude_none=True), now, c)
    probe = {"model": req.model}
    await _local_executor(p, probe)                  # refuse a cloud / unknown model now, not at 3 a.m.
    sid = uuid.uuid4().hex
    _write("INSERT INTO code_schedules (id, owner, name, task, path, model, spec, cron, status, next_run, max_runtime_s, "
           "notify, principal, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,'active',?,?,?,?,?,?)",
           (sid, p.user_id, req.name.strip(), req.task.strip(), req.path, req.model,
            json.dumps(req.schedule.model_dump(exclude_none=True)), cron, first,
            min(req.max_runtime_s or c["max_runtime"], c["max_runtime"]), req.notify,
            json.dumps({"user_id": p.user_id, "scopes": list(p.scopes), "token_name": f"code-schedule:{sid}",
                        "declared_scope": p.declared_scope, "display_name": p.display_name}), now, now))
    log.info("code schedule %s created by %s (%s)", sid, p.user_id, req.schedule.kind)
    return _public(get(sid) or {})


@router.get("/v1/code/schedules")
async def list_schedules(p: Principal = Depends(require_principal)):
    _guard(p)
    return {"results": [_public(s) for s in _rows("SELECT * FROM code_schedules WHERE owner=? ORDER BY created_at",
                                                  (p.user_id,))]}


@router.get("/v1/code/schedules/{sid}")
async def get_schedule(sid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    return _public(_own(sid, p))


@router.get("/v1/code/schedules/{sid}/runs")
async def runs(sid: str, limit: int = Query(20, ge=1, le=100), p: Principal = Depends(require_principal)):
    _guard(p)
    _own(sid, p)
    return {"results": runs_of(sid, limit)}


@router.delete("/v1/code/schedules/{sid}")
async def cancel(sid: str, p: Principal = Depends(require_principal)):
    """Cancel: no further run starts and a running one is aborted. The rows stay (audit)."""
    _guard(p)
    s = _own(sid, p)
    _update(sid, status="cancelled", next_run=None)
    aborted = 0
    for run in _rows("SELECT * FROM code_schedule_runs WHERE schedule_id=? AND status IN ('queued','started')", (sid,)):
        if run.get("session_id"):
            try:
                await HOOKS["abort"](run["session_id"])
            except Exception:  # noqa: BLE001
                log.exception("code schedule %s: abort on cancel", sid)
        _update_run(run["id"], status="cancelled", finished=time.time())
        aborted += 1
    log.info("code schedule %s cancelled by %s (%d runs aborted)", s["id"], p.user_id, aborted)
    return {"cancelled": True, "aborted_runs": aborted}
