# SPDX-License-Identifier: AGPL-3.0-only
"""The weekly review for the person (SPEC §168.6): web-first, Settings → Chat.

  GET  /v1/self-review                     settings, the latest review, pending eval cases
  PUT  /v1/self-review/settings            {mode?, day?, time?} ("" / null-like reset to the server's)
  POST /v1/self-review/run                 {dry_run?: true} — run now in the background
  POST /v1/self-review/eval-cases/{id}     {decision: approve|reject}
"""
from __future__ import annotations

import time
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import spaces
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import evalcases, review, store

router = APIRouter(prefix="/v1/self-review")


def _person(p: Principal) -> str:
    return spaces.person(p)


def _latest(person: str):
    r = store.latest_review(person)
    if r is None:
        return None
    return {"id": r["id"], "status": r["status"], "mode": r["mode"], "trigger": r["trigger"],
            "started_at": r["started"], "finished_at": r.get("finished"), "report": r.get("report")}


@router.get("")
async def get_review(p: Principal = Depends(require_principal)):
    person = _person(p)
    return {"settings": review.public_settings(person), "latest": _latest(person),
            "running": store.running(person),
            "eval_cases": [evalcases.public(x) for x in store.pending_eval_cases(person)]}


class SettingsIn(BaseModel):
    mode: Optional[str] = Field(None, pattern=r"^(|off|dry_run|on)$")
    day: Optional[int] = Field(None, ge=-1, le=6)          # -1 = the server's day
    time: Optional[str] = Field(None, pattern=r"^(|([01]\d|2[0-3]):[0-5]\d)$")


@router.put("/settings")
async def put_settings(req: SettingsIn, p: Principal = Depends(require_principal)):
    person = _person(p)
    fields = {}
    if req.mode is not None:
        fields["mode"] = req.mode or None
    if req.day is not None:
        fields["day"] = None if req.day < 0 else req.day
    if req.time is not None:
        fields["time"] = req.time or None
    store.put_settings(person, **fields)
    return {"settings": review.public_settings(person)}


class RunIn(BaseModel):
    dry_run: bool = True


@router.post("/run", status_code=202)
async def run_now(req: Optional[RunIn] = None, p: Principal = Depends(require_principal)):
    """«Prova adesso»: a dry run unless the person asks for a live one AND
    their mode is `on`. At most one every `SELF_REVIEW_MANUAL_GAP_S`."""
    person = _person(p)
    dry = True if req is None else req.dry_run
    if not dry and review.effective(person)["mode"] != "on":
        raise ApiError(409, "self_review.not_on", "the weekly review is not on: only a dry run")
    if store.running(person):
        raise ApiError(409, "self_review.running", "a review is already running")
    last = store.latest_review(person)
    if last and last["trigger"] == "manual" and time.time() - float(last["started"]) < review.manual_gap_s():
        raise ApiError(429, "self_review.too_soon", "a review ran a moment ago")
    review.spawn_manual(person, "dry_run" if dry else "on")
    return {"status": "running"}


class DecisionIn(BaseModel):
    decision: str = Field(..., pattern=r"^(approve|reject)$")


@router.post("/eval-cases/{eid}")
async def decide(eid: str, req: DecisionIn, p: Principal = Depends(require_principal)):
    person = _person(p)
    row = evalcases.approve(person, eid) if req.decision == "approve" else evalcases.reject(person, eid)
    return {"eval_case": evalcases.public({**row, "person": person})}
