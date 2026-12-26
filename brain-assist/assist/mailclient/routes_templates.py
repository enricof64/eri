# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/templates` (ERI Mail M9 slice 5): a person's reply templates, with the closed set of variables filled by the server.
Person-only like every mail route, rate limited, off (404 `mail.templates_disabled`) unless `MAIL_TEMPLATES_ENABLED`. Nothing is
sent: the composer places a filled text in a draft the person reads."""
from __future__ import annotations

import asyncio
import re

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import templates as T
from .routes_common import _person, _rate

router = APIRouter()
_ID = re.compile(r"^tp_[0-9a-f]{16}$")


def _on() -> None:
    if not T.enabled():
        raise ApiError(404, "mail.templates_disabled", "templates are not enabled on this server")


def _id(v: str) -> str:
    if not _ID.match(v):
        raise ApiError(404, "mail.template_not_found", "no such template")
    return v


async def _run(fn, *a):
    try:
        return await asyncio.to_thread(fn, *a)
    except T.TemplateError as e:
        raise ApiError(e.status, e.code, str(e)) from None


class TemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., max_length=T.MAX_NAME * 2)
    subject: str = Field("", max_length=T.MAX_SUBJECT * 2)
    body: str = Field(..., max_length=T.MAX_BODY * 2)


class FillIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field("", max_length=200)                  # the recipient's name, as the composer knows it
    me: str = Field("", max_length=200)                    # the person's own display name
    tz: str = Field("UTC", max_length=64)


@router.get("/templates")
async def list_templates(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "templates", 120)
    return {"templates": await _run(T.list_all, uid), "variables": list(T.VARIABLES), "limit": T.MAX_TEMPLATES}


@router.post("/templates")
async def create_template(req: TemplateIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "templates_w", 30)
    return await _run(T.create, uid, req.name, req.subject, req.body)


@router.put("/templates/{tid}")
async def update_template(tid: str, req: TemplateIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "templates_w", 30)
    return await _run(T.update, uid, _id(tid), req.name, req.subject, req.body)


@router.delete("/templates/{tid}")
async def delete_template(tid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "templates_w", 30)
    await _run(T.delete, uid, _id(tid))
    return {"deleted": True}


@router.post("/templates/{tid}/fill")
async def fill_template(tid: str, req: FillIn, p: Principal = Depends(require_principal)):
    """The template with its variables filled, as `{subject, body}`: text for a draft, never sent from here."""
    uid = _person(p)
    _on()
    _rate(uid, "templates", 120)
    t = await _run(T.get, uid, _id(tid))
    return {"id": t["id"], "subject": T.fill(t["subject"], name=req.name, me=req.me, tz=req.tz), "body": T.fill(t["body"], name=req.name, me=req.me, tz=req.tz)}
