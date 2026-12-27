# SPDX-License-Identifier: MPL-2.0
"""The signals the proactivity about people reads (roadmap C3): `POST /v1/people/signals`, a read-only composition of three
eri-pim routes (the heatmap summary, the open commitments, the card's birthday).

It exists because brain-assist does not hold the signed identity eri-pim wants: eri-brain-api does (`pim_client`). The route
answers only for the people the caller names (the ones the owner opted in), only when `CRM_BACKEND=pim`, and it writes nothing.
A commitment's text goes back to the caller in the answer (that is what the draft is made from) and nowhere else: no log
line, no error message of this module carries a request or an answer value.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional

from brain_core.auth.deps import require_actor as any_actor
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import pim_client as _pim
from .birthday_events import TAG as BIRTHDAY_TAG
from .identity import _guard_service

router = APIRouter()
log = logging.getLogger(__name__)
MAX_PEOPLE = 100
_PARALLEL = 5


class SignalsReq(BaseModel):
    user_id: str = ""
    people: List[int] = Field(default_factory=list, max_length=MAX_PEOPLE)
    today: Optional[str] = None            # the caller's local date (YYYY-MM-DD): "in how many days" is the person's clock, not ours


def days_to_birthday(birthdate: Any, today: date) -> Optional[int]:
    """Days from `today` to the next occurrence of the month and day of `birthdate` (0 = today); a 29 February falls on 1 March
    in a year that has none. None when it is not a date."""
    try:
        b = date.fromisoformat(str(birthdate)[:10])
    except ValueError:
        return None
    for year in (today.year, today.year + 1):
        try:
            nxt = b.replace(year=year)
        except ValueError:
            nxt = date(year, 3, 1)
        if nxt >= today:
            return (nxt - today).days
    return None


async def _one(act: Any, uid: str, pid: int, today: date, commitments: List[Dict[str, Any]], sem: asyncio.Semaphore):
    async with sem:
        out: Dict[str, Any] = {"id": pid, "name": "", "days_since": None, "birthday_in": None, "commitments": commitments}
        try:
            heat = await _pim.call(act, "GET", f"/v1/pim/people/{pid}/heatmap", params={"user_id": uid, "year": today.year})
            out["days_since"] = ((heat or {}).get("summary") or {}).get("days_since")
        except HTTPException as e:
            # the switch is off: no heatmap, but the card can still tell a birthday; any other refusal, or a person that is
            # not there, is no signal at all
            if not (e.status_code == 404 and e.detail == "pim.interactions_disabled"):
                if e.status_code in (403, 404):
                    return None
                raise
        try:
            card = await _pim.call(act, "GET", f"/v1/crm/contacts/{pid}", params={"user_id": uid})
        except HTTPException as e:
            if e.status_code == 404:
                return None
            raise
        c = (card or {}).get("contact") or {}
        out["name"] = str(c.get("complete_name") or c.get("first_name") or "")[:120]
        bd = (((c.get("information") or {}).get("dates") or {}).get("birthdate") or {}).get("date")
        # a heads-up only for the contacts whose birthday switch is on: no switch, no reminder
        opted = BIRTHDAY_TAG in ((card or {}).get("tags") or [])
        out["birthday_in"] = days_to_birthday(bd, today) if bd and opted else None
        return out


@router.post("/v1/people/signals")
async def people_signals(req: SignalsReq, act=Depends(any_actor)):
    uid = _guard_service(act, req.user_id)
    if not _pim.on("crm"):
        raise HTTPException(503, "people signals need the pim backend (CRM_BACKEND=pim)",
                            headers={"X-Error-Code": "people.pim_required"})
    try:
        today = date.fromisoformat(req.today) if req.today else datetime.now().date()
    except ValueError:
        raise HTTPException(422, "today must be YYYY-MM-DD")
    want = list(dict.fromkeys(req.people))
    if not want:
        return {"user_id": uid, "today": today.isoformat(), "people": []}
    by_person: Dict[int, List[Dict[str, Any]]] = {}
    try:
        rows = await _pim.call(act, "GET", "/v1/pim/commitments",
                               params={"user_id": uid, "status": "open", "direction": "owed_by_me"})
        for c in (rows or {}).get("commitments") or []:
            pid = c.get("person_id")
            if pid in want:
                by_person.setdefault(pid, []).append({"id": c.get("id"), "text": str(c.get("text") or "")[:300],
                                                      "due": c.get("due")})
    except HTTPException as e:
        if e.status_code not in (403, 404):
            raise
    sem = asyncio.Semaphore(_PARALLEL)
    got = await asyncio.gather(*(_one(act, uid, pid, today, by_person.get(pid, []), sem) for pid in want))
    return {"user_id": uid, "today": today.isoformat(), "people": [g for g in got if g]}
