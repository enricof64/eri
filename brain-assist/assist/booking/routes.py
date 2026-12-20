# SPDX-License-Identifier: MPL-2.0
"""`/v1/booking/*`: the owner's management API (SPEC 952.7). The person's own token only, like `/v1/agenda`: there is no `user_id`
parameter, a service token (`all`) is refused, and inside a work space the booking page still belongs to the PERSON."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import manage, service

router = APIRouter(prefix="/v1/booking")


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "booking.person_only", "ERI Booking works on a person's own token")
    from .. import spaces
    return spaces.person(p)


class Body(BaseModel):
    model_config = {"extra": "allow"}


@router.get("/options")
async def options(p: Principal = Depends(require_principal)):
    return await manage.options(_person(p))


@router.get("/profile")
async def get_profile(p: Principal = Depends(require_principal)):
    return {"profile": manage.profile_view(_person(p))}


@router.put("/profile")
async def put_profile(body: Body, p: Principal = Depends(require_principal)):
    return {"profile": await manage.put_profile(_person(p), body.model_dump())}


@router.get("/schedules")
async def schedules(p: Principal = Depends(require_principal)):
    return {"schedules": manage.list_schedules(_person(p))}


@router.post("/schedules")
async def new_schedule(body: Body, p: Principal = Depends(require_principal)):
    return manage.put_schedule(_person(p), None, body.model_dump())


@router.put("/schedules/{schedule_id}")
async def put_schedule(schedule_id: str, body: Body, p: Principal = Depends(require_principal)):
    return manage.put_schedule(_person(p), schedule_id, body.model_dump())


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: str, p: Principal = Depends(require_principal)):
    manage.delete_schedule(_person(p), schedule_id)
    return {"ok": True}


class OverrideIn(BaseModel):
    day: str = Field(max_length=10)
    kind: str = Field(max_length=10)
    windows: List[List[str]] = Field(default_factory=list, max_length=12)


@router.put("/schedules/{schedule_id}/overrides")
async def put_override(schedule_id: str, body: OverrideIn, p: Principal = Depends(require_principal)):
    return manage.put_override(_person(p), schedule_id, body.day, body.kind, body.windows)


@router.delete("/schedules/{schedule_id}/overrides")
async def delete_override(schedule_id: str, day: str = Query(max_length=10), kind: str = Query(max_length=10),
                          p: Principal = Depends(require_principal)):
    return manage.delete_override(_person(p), schedule_id, day, kind)


@router.get("/types")
async def types(p: Principal = Depends(require_principal)):
    return {"types": manage.list_types(_person(p))}


@router.post("/types")
async def new_type(body: Body, p: Principal = Depends(require_principal)):
    return await manage.create_type(_person(p), body.model_dump())


@router.patch("/types/{type_id}")
async def patch_type(type_id: str, body: Body, p: Principal = Depends(require_principal)):
    return await manage.update_type(_person(p), type_id, body.model_dump())


@router.delete("/types/{type_id}")
async def delete_type(type_id: str, p: Principal = Depends(require_principal)):
    manage.delete_type(_person(p), type_id)
    return {"ok": True}


class InviteIn(BaseModel):
    label: str = Field("", max_length=80)
    days_valid: int = Field(7, ge=1, le=365)
    max_uses: int = Field(1, ge=1, le=100)


@router.post("/types/{type_id}/invites")
async def new_invite(type_id: str, body: InviteIn, p: Principal = Depends(require_principal)):
    return manage.create_invite(_person(p), type_id, body.label, body.days_valid, body.max_uses)


@router.get("/invites")
async def invites(p: Principal = Depends(require_principal)):
    return {"invites": manage.list_invites(_person(p))}


@router.delete("/invites/{invite_id}")
async def delete_invite(invite_id: str, p: Principal = Depends(require_principal)):
    manage.delete_invite(_person(p), invite_id)
    return {"ok": True}


@router.get("/bookings")
async def bookings(status: str = Query("", max_length=16), from_utc: Optional[int] = Query(None),
                   limit: int = Query(100, ge=1, le=500), p: Principal = Depends(require_principal)):
    return {"bookings": manage.list_bookings(_person(p), status, from_utc, limit)}


class DecisionIn(BaseModel):
    reason: str = Field("", max_length=200)


@router.post("/bookings/{booking_id}/approve")
async def approve(booking_id: str, p: Principal = Depends(require_principal)):
    return await service.approve(_person(p), booking_id)


@router.post("/bookings/{booking_id}/decline")
async def decline(booking_id: str, body: DecisionIn, p: Principal = Depends(require_principal)):
    return await service.decline(_person(p), booking_id, body.reason)


@router.post("/bookings/{booking_id}/cancel")
async def cancel(booking_id: str, body: DecisionIn, p: Principal = Depends(require_principal)):
    return await service.cancel(_person(p), booking_id, body.reason)


class HoldIn(BaseModel):
    start: datetime
    end: datetime
    note: str = Field("", max_length=80)


@router.get("/holds")
async def holds(p: Principal = Depends(require_principal)):
    return {"holds": manage.list_holds(_person(p))}


@router.post("/holds")
async def new_hold(body: HoldIn, p: Principal = Depends(require_principal)):
    return manage.add_hold(_person(p), body.start, body.end, body.note)


@router.delete("/holds/{hold_id}")
async def delete_hold(hold_id: str, p: Principal = Depends(require_principal)):
    manage.delete_hold(_person(p), hold_id)
    return {"ok": True}


class ForgetIn(BaseModel):
    email: str = Field(max_length=254)


@router.post("/forget")
async def forget(body: ForgetIn, p: Principal = Depends(require_principal)):
    return {"erased": await manage.forget_email(_person(p), body.email)}
