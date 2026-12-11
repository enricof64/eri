# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/exact-schedules` — the caller's exact-time rows of the system jobs (SPEC §890).

Owner-scoped like `/v1/schedules`. The prefix is NOT under `/v1/schedules/`: that router has `GET /{sid}`, which
would capture a sibling path. Answers 503 while `SYSTEM_JOBS_MODE` is `off` (the default). There is no DELETE: a
system row is switched off from the person's own settings (Notifications, Agenda, News), which it follows.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from .system_rows import BUILTINS, enabled, ensure_row, get_row, list_for, mode, runs_for, wake

router = APIRouter(prefix="/v1/exact-schedules")


class MaterialiseIn(BaseModel):
    job: str = Field(min_length=1, max_length=40)
    slot: Optional[str] = Field(None, max_length=40)
    timezone: Optional[str] = Field(None, max_length=64)


def _guard(p: Principal) -> None:
    if not enabled():
        raise ApiError(503, "system_jobs.disabled", "exact-time system jobs are not enabled on this server")
    if p.unrestricted:
        raise ApiError(403, "system_jobs.forbidden", "an 'all' token is not a person: use a personal token")
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "system_jobs.personal_only", "system jobs belong to the personal space")


def _iso(ts: Optional[float], tz: str) -> Optional[str]:
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).isoformat() if ts else None


def public(r: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": r["id"], "job": r["job"], "slot": r["slot"], "timezone": r["tz"], "enabled": r["enabled"],
            "next_run": r.get("next_run"), "next_run_local": _iso(r.get("next_run"), r["tz"]),
            "last_run_at": r.get("last_run_at"), "last_status": r.get("last_status"),
            "last_detail": r.get("last_detail"), "mode": mode()}


@router.get("")
async def list_rows(p: Principal = Depends(require_principal)):
    _guard(p)
    return {"mode": mode(), "jobs": {k: list(b.slots) for k, b in BUILTINS.items()},
            "schedules": [public(r) for r in list_for(p.user_id)]}


@router.post("")
async def materialise(req: MaterialiseIn, p: Principal = Depends(require_principal)):
    """Create (idempotently) the caller's rows of one system job from their own preferences."""
    _guard(p)
    b = BUILTINS.get(req.job)
    if b is None:
        raise ApiError(422, "system_jobs.unknown_job", f"job must be one of {', '.join(BUILTINS)}")
    if req.slot is not None and req.slot not in b.slots:
        raise ApiError(422, "system_jobs.unknown_slot", f"slot must be one of {', '.join(b.slots)}")
    if req.timezone is not None:
        try:
            ZoneInfo(req.timezone)
        except Exception:  # noqa: BLE001
            raise ApiError(422, "system_jobs.timezone", "unknown timezone")
    out = [ensure_row(p.user_id, req.job, s, req.timezone) for s in ([req.slot] if req.slot else b.slots)]
    wake()
    return {"schedules": [public(r) for r in out if r]}


@router.get("/{rid}")
async def one(rid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    r = get_row(rid)
    if r is None or r["owner"] != p.user_id:
        raise ApiError(404, "system_jobs.not_found", "not found")
    return {**public(r), "runs": [{"id": x["id"], "status": x["status"], "scheduled_for": x["scheduled_for"],
                                   "finished": x["finished"], "mode": x["mode"], "detail": x["detail"]}
                                  for x in runs_for(rid)]}
