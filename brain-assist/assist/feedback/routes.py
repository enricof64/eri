# SPDX-License-Identifier: AGPL-3.0-only
"""«Non va» routes (SPEC §152), next to the history's.

  POST /v1/history/conversations/{cid}/messages/{mid}/feedback   {note?} → queue the diagnosis
  GET  /v1/history/conversations/{cid}/messages/{mid}/feedback   the report's state and verdict
  GET  /v1/history/telemetry?days=7[&owner=]   per-surface LLM step figures (SPEC §180.8), admins only
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from .. import authz
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service, telemetry

router = APIRouter(prefix="/v1/history")


class FeedbackIn(BaseModel):
    note: str = Field("", max_length=1000)
    # Consent to copy the question, the answer and the note into the ticket of a (possibly shared) project.
    # Default NO: the ticket then carries the diagnosis' structure only (audit 2026-12-04 P-15).
    share_text: bool = False


@router.post("/conversations/{cid}/messages/{mid}/feedback", status_code=202)
async def post_feedback(cid: str, mid: str, req: FeedbackIn | None = None,
                        p: Principal = Depends(require_principal)):
    return await service.submit(p, cid, mid, (req.note if req else ""), bool(req and req.share_text))


@router.get("/conversations/{cid}/messages/{mid}/feedback")
async def get_feedback(cid: str, mid: str, p: Principal = Depends(require_principal)):
    return await service.read(p, cid, mid)


@router.get("/telemetry")
async def get_telemetry(days: float = Query(7.0, gt=0, le=90), owner: str = Query("", max_length=64),
                        p: Principal = Depends(require_principal)):
    """Aggregate per-step telemetry of recorded turns (numbers only)."""
    if not await authz.is_admin(p):
        raise ApiError(403, "telemetry.admin_only", "telemetry is for administrators")
    return telemetry.report(days, owner.strip().lower())
