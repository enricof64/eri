# SPDX-License-Identifier: MPL-2.0
"""`/v1/people-proactive` (roadmap C3): the person's settings, the proposals sent, and dismiss / snooze.

Always the CALLER's own data (no `user_id` parameter). A service token, an agent token and a work space are refused: this is data
about other people, and the only things that can be done with a proposal (dismiss, snooze) are a person's. There is no route that
sends a message: a proposal is a draft the person copies.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import prefs, rules, runner, store

router = APIRouter(prefix="/v1/people-proactive")
SNOOZE_MAX = 90


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "people_proactive.person_only", "this is a person's own setting: it does not work on a service token")
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "people_proactive.space_not_allowed", "proposals about people are for the personal space")
    from .. import spaces
    return spaces.person(p)


class PrefsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Optional[StrictBool] = None
    quiet_start: Optional[str] = Field(None, max_length=5)
    quiet_end: Optional[str] = Field(None, max_length=5)
    max_per_day: Optional[int] = None
    birthday_lead_days: Optional[int] = None
    people: Optional[Dict[str, Optional[Dict[str, Any]]]] = None


class SnoozeIn(BaseModel):
    days: int = Field(7, ge=1, le=SNOOZE_MAX)


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    uid = _person(p)
    return {**prefs.get(uid), "defaults": prefs.DEFAULTS, "kinds": list(rules.KINDS),
            "limits": {k: {"min": a, "max": b} for k, (a, b) in prefs.LIMITS.items()},
            "cadence": {"min": prefs.CADENCE[0], "max": prefs.CADENCE[1], "default": prefs.DEFAULT_CADENCE}}


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    return await prefs.put(uid, req.model_dump(exclude_unset=True))


@router.get("/proposals")
async def list_proposals(p: Principal = Depends(require_principal)) -> Dict[str, List[Dict[str, Any]]]:
    return {"proposals": store.recent(_person(p))}


def _mine(uid: str, pid: str) -> Dict[str, Any]:
    row = store.get(uid, pid)
    if not row:
        raise ApiError(404, "people_proactive.not_found", "no such proposal")
    return row


@router.post("/proposals/{pid}/dismiss")
async def dismiss(pid: str, p: Principal = Depends(require_principal)):
    """No: not this one. It stays quiet for a long time (a birthday for the year, a commitment for a month, a silence for twice
    the cadence), and the next run does not bring it back."""
    uid = _person(p)
    row = _mine(uid, pid)
    cadence = int((prefs.get(uid)["people"].get(str(row["person_id"])) or {}).get("cadence_days") or prefs.DEFAULT_CADENCE)
    days = rules.cooldown_days(row["kind"], "dismissed", cadence)
    until = (_today(uid) + timedelta(days=days)).isoformat()
    store.set_state(uid, pid, "dismissed")
    store.suppress(uid, row["key"], until)
    return {"id": pid, "state": "dismissed", "quiet_until": until}


@router.post("/proposals/{pid}/snooze")
async def snooze(pid: str, req: SnoozeIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    row = _mine(uid, pid)
    until = (_today(uid) + timedelta(days=req.days)).isoformat()
    store.set_state(uid, pid, "snoozed")
    store.suppress(uid, row["key"], until)
    return {"id": pid, "state": "snoozed", "quiet_until": until}


def _today(uid: str):
    return runner.local_now().date()
