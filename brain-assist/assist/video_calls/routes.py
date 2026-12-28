# SPDX-License-Identifier: MPL-2.0
"""The host API: `/v1/calls/video`. A signed-in PERSON (the same auth as the other app routes); never an "all" token, a shared
chat, a work space or a project agent. Every route answers 404 `video.off` until `VIDEO_CALLS_ENABLED`.

    POST   /v1/calls/video                      create  -> {call_id, host_url, guest_url, expires_at, features}
    GET    /v1/calls/video                      the person's active calls
    GET    /v1/calls/video/{call_id}            status, counts
    DELETE /v1/calls/video/{call_id}            end now
    POST   /v1/calls/video/{call_id}/rotate     new guest link, the old ones stop working
    POST   /v1/calls/video/{call_id}/recording  {action: start|stop}: the host's record button
    GET    /v1/calls/video/{call_id}/lobby      who is waiting;  POST .../lobby/{wait_id} {admit}
    PUT    /v1/calls/video/kill                 administrator kill switch
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from .. import authz
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import service

router = APIRouter(prefix="/v1/calls/video")


def _person(p: Principal) -> str:
    service.guard()
    if authz.is_service(p) or getattr(p, "speaker", "") or getattr(p, "space", None) is not None \
            or getattr(p, "shared_folder", None) or getattr(p, "project_agent", None) is not None:
        raise ApiError(403, "video.not_a_person", "use a personal token: this is not available to integrations or shared chats")
    return p.user_id


class CreateIn(BaseModel):
    title: Optional[str] = Field(None, max_length=120)
    ttl_s: Optional[int] = Field(None, ge=60, le=30 * 86400)
    e2ee: bool = True
    password: Optional[str] = Field(None, min_length=4, max_length=128)
    lobby: bool = False
    recording: Literal["off", "host"] = "off"
    contact_ref: Optional[str] = Field(None, max_length=200)
    recording_indicator: bool = True        # additive: shown to guests while recording; only the host may turn it off

    @field_validator("title", "password", "contact_ref", "ttl_s", mode="before")
    @classmethod
    def _blank_is_absent(cls, v):
        """An app form sends "" or null for a field the person left empty: that means "not given", not an error."""
        return None if v is None or (isinstance(v, str) and not v.strip()) else v

    @field_validator("e2ee", "lobby", "recording_indicator", mode="before")
    @classmethod
    def _null_is_default(cls, v, info):
        return {"e2ee": True, "lobby": False, "recording_indicator": True}[info.field_name] if v is None else v

    @field_validator("recording", mode="before")
    @classmethod
    def _recording_default(cls, v):
        return "off" if v is None or v == "" else v


class RotateIn(BaseModel):
    e2ee_key: Optional[str] = Field(None, max_length=64)


class RecordingIn(BaseModel):
    action: Literal["start", "stop"]
    e2ee_key: Optional[str] = Field(None, max_length=64)     # needed to START on an end-to-end encrypted call
    indicator: Optional[bool] = None


class AdmitIn(BaseModel):
    admit: bool


class KillIn(BaseModel):
    killed: bool


@router.post("")
async def create_route(body: CreateIn, p: Principal = Depends(require_principal)):
    return service.create(_person(p), body.model_dump())


@router.get("")
async def list_route(p: Principal = Depends(require_principal)):
    return {"calls": service.list_active(_person(p))}


@router.put("/kill")
async def kill_route(body: KillIn, p: Principal = Depends(require_principal)):
    service.guard()
    if not await authz.is_admin(p):
        raise ApiError(403, "video.admin_only", "administrators only")
    out = service.set_killed(p.user_id, body.killed)
    if body.killed:
        await service.kill_all_rooms()
    return out


@router.get("/{call_id}")
async def status_route(call_id: str, p: Principal = Depends(require_principal)):
    return await service.status(_person(p), call_id)


@router.delete("/{call_id}")
async def end_route(call_id: str, p: Principal = Depends(require_principal)):
    return await service.end(_person(p), call_id)


@router.post("/{call_id}/rotate")
async def rotate_route(call_id: str, body: Optional[RotateIn] = None, p: Principal = Depends(require_principal)):
    return service.rotate(_person(p), call_id, body.e2ee_key if body else None)


@router.post("/{call_id}/recording")
async def recording_route(call_id: str, body: RecordingIn, p: Principal = Depends(require_principal)):
    return await service.recording(_person(p), call_id, body.action, key=body.e2ee_key, indicator=body.indicator)


@router.get("/{call_id}/lobby")
async def lobby_route(call_id: str, p: Principal = Depends(require_principal)):
    return {"waiting": service.lobby(_person(p), call_id)}


@router.post("/{call_id}/lobby/{wait_id}")
async def admit_route(call_id: str, wait_id: str, body: AdmitIn, p: Principal = Depends(require_principal)):
    return service.decide(_person(p), call_id, wait_id, body.admit)
