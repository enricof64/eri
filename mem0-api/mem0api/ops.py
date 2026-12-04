# SPDX-License-Identifier: AGPL-3.0-only
"""Operational probes: `/health/deep` and `/metrics` (reliability audit 2026-12-04, R10 and A10).

`/health` stays the static liveness probe. `/health/deep` answers "is this API usable": the
database answers, and the schema is the one this code expects. Pending migrations make it
`degraded` (200), never a refusal to start: a deploy that lands before `migrate.py` must be
visible, not a crash loop. Both routes are public like `/health` and return counts and states
only (no user, no text, no id).
"""
from __future__ import annotations

import logging
import time
from typing import Any, Dict

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from brain_core import prom

from . import store

log = logging.getLogger("mem0api.ops")
router = APIRouter()
_STARTED = time.time()
_REQ: Dict[str, int] = {}          # "2xx" -> count, never a path
_LAT_SUM = [0.0]
_PENDING_CACHE: Dict[str, Any] = {"at": 0.0, "out": None}
PENDING_CACHE_S = 30.0


def migration_state() -> Dict[str, Any]:
    """{"ok": bool, "pending": n|None, ...}; `pending` is None when it cannot be told
    (database down, migrations not shipped): unknown is never reported as 0."""
    now = time.time()
    if _PENDING_CACHE["out"] is not None and now - _PENDING_CACHE["at"] < PENDING_CACHE_S:
        return _PENDING_CACHE["out"]
    from brain_core.db import migrate
    try:
        conn = store.get_pg_conn()
        try:
            out = {"ok": True, **migrate.pending_report(conn)}
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001 - reported, never raised
        out = {"ok": False, "pending": None, "error": type(e).__name__}
    _PENDING_CACHE.update(at=now, out=out)
    return out


def check_migrations_at_startup() -> Dict[str, Any]:
    """Log one loud line when the database is behind the code. Never raises, never blocks start."""
    st = migration_state()
    if st.get("ok") and st.get("pending"):
        log.warning("%d PENDING DATABASE MIGRATION(S): %s -- run packages/brain_core/db/migrate.py",
                    st["pending"], ", ".join(st["pending_versions"]))
    elif st.get("ok") and (st.get("drifted") or st.get("missing")):
        log.warning("schema_migrations drift: %s drifted, %s missing from disk", st["drifted"], st["missing"])
    elif not st.get("ok"):
        log.warning("could not check migrations at startup: %s", st.get("error"))
    return st


@router.get("/health/deep")
def health_deep():
    st = migration_state()
    if not st["ok"]:
        # Either the database is down or the check cannot run: say which, 503 only for the database
        db_down = st.get("error") not in ("MigrationError",)
        return JSONResponse({"status": "fail" if db_down else "degraded", "migrations": st},
                            status_code=503 if db_down else 200)
    degraded = bool(st["pending"] or st["drifted"])
    return {"status": "degraded" if degraded else "ok", "migrations": st}


@router.get("/metrics")
def metrics():
    st = migration_state()
    ms = [("mem0api_up", "gauge", "1 while the process answers", [(None, 1)]),
          ("mem0api_uptime_seconds", "gauge", "seconds since process start", [(None, time.time() - _STARTED)]),
          ("mem0api_db_up", "gauge", "1 when the database answered the last migration check",
           [(None, 1 if st["ok"] else 0)]),
          ("mem0api_migrations_pending", "gauge", "migrations on disk not yet applied (-1 = unknown)",
           [(None, st["pending"] if st["pending"] is not None else -1)]),
          ("mem0api_http_requests_total", "counter", "HTTP requests by status class",
           [({"class": c}, n) for c, n in sorted(_REQ.items())] or [({"class": "2xx"}, 0)]),
          ("mem0api_http_request_seconds_total", "counter", "sum of request durations", [(None, _LAT_SUM[0])])]
    return Response(prom.render(ms), media_type=prom.CONTENT_TYPE)


async def count_requests(request: Request, call_next):
    t0 = time.perf_counter()
    resp = await call_next(request)
    c = f"{resp.status_code // 100}xx"
    _REQ[c] = _REQ.get(c, 0) + 1
    _LAT_SUM[0] += time.perf_counter() - t0
    return resp
