# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/mail/…` (SPEC §263): the composer card's endpoints and the per-mailbox
`send_policy`. ALWAYS the caller's own session (`mail_card.require_person`): a
service token, a work space, a shared chat, an agent profile or the LAN
break-glass is refused. The Send click is the only way a person's mailbox
sends; the model has no route here."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import mail_card
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/mail")

_ID = r"^mc_[0-9a-f]{32}$"


class Fields(BaseModel):
    to: list = Field(default_factory=list, max_length=60)
    cc: list = Field(default_factory=list, max_length=60)
    subject: str = Field("", max_length=2000)
    body: str = Field("", max_length=60000)


class SendIn(BaseModel):
    nonce: str = Field(..., min_length=8, max_length=64)
    mode: str = Field("now", max_length=8)
    account: str = Field("", max_length=64)
    fields: Fields


class UndoIn(BaseModel):
    nonce: str = Field(..., min_length=8, max_length=64)


class RewriteIn(BaseModel):
    instruction: str = Field(..., max_length=1000)
    fields: Fields


class CheckIn(BaseModel):
    to: list = Field(default_factory=list, max_length=60)
    cc: list = Field(default_factory=list, max_length=60)
    account: str = Field("", max_length=64)


class PolicyIn(BaseModel):
    account: str = Field(..., max_length=64)
    policy: str = Field(..., max_length=16)


def _fields(f: Fields) -> Dict[str, Any]:
    return {"to": f.to, "cc": f.cc, "subject": f.subject, "body": f.body}


@router.get("/cards/{card_id}")
async def get_card(card_id: str, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return {"card": await mail_card.view(card_id, uid)}


@router.post("/cards/{card_id}/check")
async def check(card_id: str, req: CheckIn, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    r = mail_card._get_row(card_id, uid)
    boxes = await mail_card.person_boxes(uid)
    acc = next((a for a in boxes if a.name == (req.account or r["account"])), None)
    addrs = mail_card._addresses(req.to, "To") + mail_card._addresses(req.cc, "Cc")
    return {"warnings": await mail_card.warnings(uid, acc, addrs[:mail_card.MAX_RECIPIENTS])}


@router.post("/cards/{card_id}/rewrite")
async def rewrite(card_id: str, req: RewriteIn, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return await mail_card.rewrite(uid, card_id, req.instruction, _fields(req.fields))


@router.post("/cards/{card_id}/send")
async def send(card_id: str, req: SendIn, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return {"card": await mail_card.send(uid, card_id, req.nonce, req.mode, _fields(req.fields), req.account)}


@router.post("/cards/{card_id}/undo")
async def undo(card_id: str, req: UndoIn, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return {"card": await mail_card.undo(uid, card_id, req.nonce)}


@router.get("/send-policy")
async def get_policy(p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    return {"auto_available": mail_card.auto_send_enabled(),
            "mailboxes": [{"account": a.name, "email": a.email, "policy": mail_card.get_policy(uid, a.name),
                           "effective": mail_card.effective_policy(uid, a.name)}
                          for a in await mail_card.person_boxes(uid)]}


@router.put("/send-policy")
async def put_policy(req: PolicyIn, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    if not any(a.name == req.account for a in await mail_card.person_boxes(uid)):
        raise ApiError(404, "mail.mailbox", "that mailbox is not yours")
    policy = mail_card.set_policy(uid, req.account, req.policy)
    return {"account": req.account, "policy": policy, "effective": mail_card.effective_policy(uid, req.account),
            "note": ("stored, but autonomous sending is not available yet: the person presses Send"
                     if policy == "auto" else "")}


def _check_id(card_id: str) -> None:
    import re
    if not re.match(_ID, card_id):
        raise ApiError(404, "mail.card_missing", "unknown or expired card")
