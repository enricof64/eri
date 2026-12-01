# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/agenda` (SPEC §35): brief preferences, the phone's calendar upload,
a preview / «send now» of the brief. Always the CALLER's own data: there is
no `user_id` parameter, and a service token (`all`) is refused — the brief
and the phone calendar belong to a person."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import phone, prefs

router = APIRouter(prefix="/v1/agenda")
SEND_EVERY_S = 60.0
_LAST_SEND: Dict[str, float] = {}


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "agenda.person_only", "ERI Agenda works on a person's own token")
    # SPEC §56: the brief is the PERSON's, whatever space the app has active
    # (in a work space `p.user_id` is the work scope, SPEC §53.2)
    from .. import spaces
    return spaces.person(p)


def _view(uid: str) -> Dict[str, Any]:
    return {**prefs.get(uid), "all_sections": list(prefs.SECTIONS),
            "window": {"from": prefs.WINDOW[0], "to": prefs.WINDOW[1]},
            "phone": phone.status(uid), "phone_ttl_s": int(phone.ttl_s())}


class PrefsIn(BaseModel):
    enabled: Optional[bool] = None
    time: Optional[str] = Field(None, max_length=5)
    days: Optional[Any] = None
    sections: Optional[List[str]] = Field(None, max_length=20)
    phone_calendar: Optional[bool] = None
    # SPEC §56: work information in the personal brief, opt-in (owner decision 1)
    work_in_brief: Optional[bool] = None
    # SPEC §71: which work spaces (empty = all of the person's)
    work_in_brief_spaces: Optional[List[str]] = Field(None, max_length=50)


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return _view(_person(p))


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    await prefs.put(uid, enabled=req.enabled, time=req.time, days=req.days, sections=req.sections,
                    phone_calendar=req.phone_calendar, work_in_brief=req.work_in_brief,
                    work_in_brief_spaces=req.work_in_brief_spaces)
    if req.phone_calendar is False:
        phone.forget(uid)
    return _view(uid)


class PhoneEventsIn(BaseModel):
    events: List[Dict[str, Any]] = Field(default_factory=list, max_length=200)
    calendars: List[str] = Field(default_factory=list, max_length=50)
    ttl_s: Optional[float] = None


@router.post("/phone-events")
async def put_phone_events(req: PhoneEventsIn, p: Principal = Depends(require_principal)):
    """The phone's work-calendar events for the next brief: kept in memory,
    for `ttl_s` (capped by `AGENDA_PHONE_TTL_S`), dropped once used."""
    uid = _person(p)
    if not prefs.get(uid)["phone_calendar"]:
        raise ApiError(409, "agenda.phone_calendar_off",
                       "turn on «phone calendar» in the ERI Agenda settings first")
    return phone.put(uid, req.events, req.calendars, req.ttl_s)


@router.get("/phone-events")
async def phone_events_status(p: Principal = Depends(require_principal)):
    """Whether events are held, how many, until when — never the events."""
    return phone.status(_person(p))


@router.delete("/phone-events")
async def forget_phone_events(p: Principal = Depends(require_principal)):
    return {"forgotten": phone.forget(_person(p))}


@router.get("/tonight")
async def tonight(p: Principal = Depends(require_principal)):
    """Tonight's dinner from the caller's own menu (ERI Chef), for the
    phone's «Oggi» widget: cheap (one read-only connector call, no model).
    `dinner` is null without a chef connector (or when it fails), "" when
    nothing is planned."""
    from .. import jobs
    from . import brief
    uid = _person(p)
    day = jobs._now().date()
    who = await brief.principal_for(uid)
    dinner = await brief._safe(brief._dinner(who, day), "dinner")
    return {"date": day.isoformat(), "dinner": dinner}


@router.get("/widget")
async def widget_today(device_id: Optional[str] = Query(None, max_length=64),
                       p: Principal = Depends(require_principal)):
    """The «Briefing» chip of the phone's «ERI Brain» widget (SPEC §177):
    today's agenda, tasks, birthdays, reminders, weather, deterministic.
    `device_id` (the phone's push id) opts that phone into the data-only
    «today changed» push."""
    from . import widget
    return await widget.build(_person(p), device_id)


class BriefIn(BaseModel):
    send: bool = False


@router.post("/brief")
async def brief_now(req: BriefIn, p: Principal = Depends(require_principal)):
    """`send: false` = preview (nothing sent, posted or consumed);
    `send: true` = compose and deliver now (at most once a minute)."""
    from .. import jobs
    uid = _person(p)
    if req.send:
        now = time.time()
        if now - _LAST_SEND.get(uid, 0.0) < SEND_EVERY_S:
            raise ApiError(429, "agenda.too_soon", "a brief was just sent: wait a minute")
        _LAST_SEND[uid] = now
    out = await jobs._briefing_for(uid, jobs._now(), dry_run=not req.send)
    if out.get("error"):
        raise ApiError(502, "agenda.brief_failed", out["error"])
    return out
