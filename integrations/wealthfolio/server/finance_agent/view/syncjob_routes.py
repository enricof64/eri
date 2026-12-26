# SPDX-License-Identifier: MPL-2.0
"""G4: what the scheduled sync did, per person. Read-only, hidden from the OpenAPI document, gated by the view flag like §919.

* `GET /app/view/v1/native/sync/status`: the caller's OWN bank connections: last success, last error CLASS (a code, never the bank's
  text), failure streak, next run, consent end and days left. Never another person's row, never an amount, an account number or a
  provider session id (the connection is named by its bank label and an opaque ref).
* `GET /app/view/v1/native/sync/health`: whether the scheduler is alive (the last pass is recent, nothing is overdue), counts only.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request

from ..identity import Caller
from ..native import syncjob
from ..native.store import StoreError, dsn_from_env
from . import routes as R
from .status_routes import now_utc

router = APIRouter(prefix="/app/view/v1/native/sync", include_in_schema=False)


async def _caller(request: Request) -> Caller:
    return R._A().identity.identify(request)


def status_store_for(request: Request) -> syncjob.SyncStatusStore:
    """A test's (`app.state.sync_status`) or the Postgres one, created once. Unavailable = 503, never an empty answer."""
    st = getattr(request.app.state, "sync_status", None)
    if st is not None:
        return st
    dsn = dsn_from_env()
    if not dsn:
        raise HTTPException(503, "the sync status is not available (no native store DSN)")
    st = syncjob.PgSyncStatus(dsn)
    request.app.state.sync_status = st
    return st


def _iso(v: Optional[datetime]) -> Optional[str]:
    return v.astimezone(timezone.utc).isoformat() if v else None


def _opaque(connection_id: str) -> str:
    return hashlib.sha256(("view:" + connection_id).encode()).hexdigest()[:12]


@router.get("/status", dependencies=[Depends(R._on)])
async def sync_status(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    from .writes import _store
    st = _store(request)
    ss = status_store_for(request)
    person = who.user.lower()
    now = now_utc(request)
    try:
        rows = {r["connection_id"]: r for r in await ss.rows(person)}
        conns = [c for c in await st.connections(person) if c.state != "pending"]
    except StoreError:
        raise HTTPException(503, "the sync status is not available right now") from None
    out = []
    for c in sorted(conns, key=lambda x: x.id):
        r = rows.get(c.id) or {}
        out.append({"connection": _opaque(c.id), "bank": c.institution_name or "", "provider": c.provider, "state": c.state,
                    "last_run_at": _iso(r.get("last_run_at")), "last_success_at": _iso(r.get("last_success_at")),
                    "last_result": r.get("last_result") or "", "last_error_class": r.get("last_error_class") or "",
                    "failure_streak": int(r.get("failure_streak") or 0), "next_run_at": _iso(r.get("next_run_at")),
                    "consent_expires_at": _iso(c.consent_expires_at), "consent_days_left": syncjob.days_left(c.consent_expires_at, now)})
    return {"connections": out}


@router.get("/health", dependencies=[Depends(R._on)])
async def sync_health(request: Request, who: Caller = Depends(_caller)) -> Dict[str, Any]:
    from .writes import _store
    st = _store(request)
    ss = status_store_for(request)
    try:
        return await syncjob.health(st, ss, now=now_utc(request), person=who.user.lower())
    except StoreError:
        raise HTTPException(503, "the sync status is not available right now") from None
