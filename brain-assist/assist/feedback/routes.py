"""«Non va» routes (SPEC §152), next to the history's.

  POST /v1/history/conversations/{cid}/messages/{mid}/feedback   {note?} → queue the diagnosis
  GET  /v1/history/conversations/{cid}/messages/{mid}/feedback   the report's state and verdict
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from . import service

router = APIRouter(prefix="/v1/history")


class FeedbackIn(BaseModel):
    note: str = Field("", max_length=1000)


@router.post("/conversations/{cid}/messages/{mid}/feedback", status_code=202)
async def post_feedback(cid: str, mid: str, req: FeedbackIn | None = None,
                        p: Principal = Depends(require_principal)):
    return await service.submit(p, cid, mid, (req.note if req else ""))


@router.get("/conversations/{cid}/messages/{mid}/feedback")
async def get_feedback(cid: str, mid: str, p: Principal = Depends(require_principal)):
    return await service.read(p, cid, mid)
