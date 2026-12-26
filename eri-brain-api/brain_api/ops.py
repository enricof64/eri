# SPDX-License-Identifier: MPL-2.0
"""Operational probes: `/health/deep` and `/metrics` (reliability audit 2026-12-04, R10 and A10).

`/health` stays the static liveness probe. `/health/deep` answers "is this API usable": the
database answers, and the schema is the one this code expects. Pending migrations make it
`degraded` (200), never a refusal to start: a deploy that lands before `migrate.py` must be
visible, not a crash loop. Both routes are public like `/health` and return counts and states
only (no user, no text, no id).
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from brain_core import prom

from . import store

log = logging.getLogger("brain_api.ops")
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
    if st.get("ok") and st.get("pending") and os.environ.get("ERI_AUTO_MIGRATE", "").lower() in ("1", "true", "yes"):
        # Opt-in: apply the versioned migrations here (advisory lock, one transaction per file, idempotent).
        # Off by default: the documented path is the backup first (docs/operate/upgrade.md section 2).
        try:
            from brain_core.db import migrate
            conn = store.get_pg_conn()
            try:
                n = migrate.upgrade(conn, migrate.discover_migrations(Path(migrate.__file__).resolve().parent / migrate.MIGRATIONS_DIRNAME),
                                    log=lambda m: log.info("migrate: %s", m) if m else None)
            finally:
                conn.close()
            log.warning("ERI_AUTO_MIGRATE: applied %d database migration(s)", n)
            _PENDING_CACHE["out"] = None
            st = migration_state()
        except Exception as e:  # noqa: BLE001 - never blocks start; the warning below still fires
            log.error("ERI_AUTO_MIGRATE failed: %s", type(e).__name__)
            _PENDING_CACHE["out"] = None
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


# SPEC 947.3.5: every metric is emitted under the new prefix AND under the old one for two
# releases, so an operator's Prometheus rules and Grafana panels keep working the day the
# service is renamed. The old prefix goes away in SPEC 947.6 S6.
_NEW_PREFIX = "eri_brain_api_"
_OLD_PREFIX = "mem0api_"  # compat:old-name


@router.get("/metrics")
def metrics():
    st = migration_state()
    base = [("up", "gauge", "1 while the process answers", [(None, 1)]),
            ("uptime_seconds", "gauge", "seconds since process start", [(None, time.time() - _STARTED)]),
            ("db_up", "gauge", "1 when the database answered the last migration check",
             [(None, 1 if st["ok"] else 0)]),
            ("migrations_pending", "gauge", "migrations on disk not yet applied (-1 = unknown)",
             [(None, st["pending"] if st["pending"] is not None else -1)]),
            ("http_requests_total", "counter", "HTTP requests by status class",
             [({"class": c}, n) for c, n in sorted(_REQ.items())] or [({"class": "2xx"}, 0)]),
            ("http_request_seconds_total", "counter", "sum of request durations", [(None, _LAT_SUM[0])])]
    from . import memory_extract as mx
    st_x = mx.stats_snapshot()
    base += [("memory_extract_runs_total", "counter", "memory extractions run by our own extractor", [(None, st_x["runs"].get("total", 0))]),
             ("memory_extract_ops_returned_total", "counter", "operations returned by the model, by kind",
              [({"kind": k}, n) for k, n in sorted(st_x["returned"].items())] or [({"kind": "ADD"}, 0)]),
             ("memory_extract_ops_kept_total", "counter", "operations kept after the quote check, by kind",
              [({"kind": k}, n) for k, n in sorted(st_x["kept"].items())] or [({"kind": "ADD"}, 0)]),
             ("memory_extract_ops_dropped_total", "counter", "operations dropped, by reason",
              [({"reason": k}, n) for k, n in sorted(st_x["dropped"].items())] or [({"reason": "none"}, 0)]),
             ("memory_extract_failures_total", "counter", "extractions that failed, by stage (model, parse)",
              [({"stage": k}, n) for k, n in sorted(st_x["failures"].items())] or [({"stage": "model"}, 0)]),
             ("memory_extract_retries_total", "counter", "second tries after an unparseable reply, by outcome (parse = tried, recovered = fixed)",
              [({"outcome": k}, n) for k, n in sorted(st_x["retries"].items())] or [({"outcome": "parse"}, 0)]),
             ("memory_extract_model_seconds_total", "counter", "sum of model latency of the extractions", [(None, st_x["seconds"])])]
    ms = [(prefix + name, kind, help_, samples)
          for prefix in (_NEW_PREFIX, _OLD_PREFIX) for name, kind, help_, samples in base]
    return Response(prom.render(ms), media_type=prom.CONTENT_TYPE)


async def count_requests(request: Request, call_next):
    t0 = time.perf_counter()
    resp = await call_next(request)
    c = f"{resp.status_code // 100}xx"
    _REQ[c] = _REQ.get(c, 0) + 1
    _LAT_SUM[0] += time.perf_counter() - t0
    return resp
