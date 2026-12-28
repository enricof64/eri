# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/…` (SPEC §263): the composer card's endpoints and the per-mailbox
`send_policy`. ALWAYS the caller's own session (`mail_card.require_person`): a
service token, a work space, a shared chat, an agent profile or the LAN
break-glass is refused. The Send click is the only way a person's mailbox
sends; the model has no route here."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from urllib.parse import unquote

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from . import attachment_files as af
from . import mail_attachments, mail_card, share_card
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/mail")

_ID = r"^mc_[0-9a-f]{32}$"


class Fields(BaseModel):
    to: list = Field(default_factory=list, max_length=60)
    cc: list = Field(default_factory=list, max_length=60)
    bcc: list = Field(default_factory=list, max_length=60)      # hidden recipients: never written into a header the others receive
    subject: str = Field("", max_length=2000)
    body: str = Field("", max_length=60000)
    # SPEC §865: the positions of the attachments that stay ticked; absent = unchanged
    attachments: Optional[List[int]] = Field(None, max_length=60)
    from_: Optional[str] = Field(None, max_length=320, alias="from")     # a send-as address the person listed for the mailbox (§941.7); absent = keep the one the card has
    rev: Optional[int] = Field(None, ge=0)                   # draft autosave: the revision the client last saw (contract §3b)

    model_config = {"populate_by_name": True}


class When(BaseModel):
    at: Optional[float] = Field(None, ge=0)                  # epoch seconds, UTC
    preset: str = Field("", max_length=16)                   # later_today | tomorrow | weekend | next_week
    tz: str = Field("UTC", max_length=64)


class SendIn(BaseModel):
    nonce: str = Field(..., min_length=8, max_length=64)
    mode: str = Field("now", max_length=8)                   # now | later | draft
    account: str = Field("", max_length=64)
    fields: Fields
    when: Optional[When] = None


class UndoIn(BaseModel):
    nonce: str = Field(..., min_length=8, max_length=64)


class RewriteIn(BaseModel):
    instruction: str = Field(..., max_length=1000)
    fields: Fields


class CheckIn(BaseModel):
    to: list = Field(default_factory=list, max_length=60)
    cc: list = Field(default_factory=list, max_length=60)
    bcc: list = Field(default_factory=list, max_length=60)
    account: str = Field("", max_length=64)


class PolicyIn(BaseModel):
    account: str = Field(..., max_length=64)
    policy: str = Field(..., max_length=16)


def _fields(f: Fields) -> Dict[str, Any]:
    d = {"to": f.to, "cc": f.cc, "bcc": f.bcc, "subject": f.subject, "body": f.body, "attachments": f.attachments, "rev": f.rev}
    if f.from_ is not None:                  # a client that does not name one leaves the identity the compose pre-filled
        d["from"] = f.from_
    return d


@router.get("/cards/{card_id}")
async def get_card(card_id: str, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return {"card": await mail_card.view(card_id, uid)}


@router.get("/cards/{card_id}/attachments/{index}/{variant}")
async def attachment_preview(card_id: str, index: int, variant: str, p: Principal = Depends(require_principal)):
    """A thumbnail (`thumb`), the full file (`preview`: an image, or the PDF itself) or a raster page (`page`, for the
    apps) of one attachment of the person's OWN card. Same renderer and headers as the share card's previews."""
    uid = mail_card.require_person(p)
    _check_id(card_id)
    r = mail_card._get_row(card_id, uid)
    if not af.rate_ok("mailatt:" + uid, 300):
        raise ApiError(429, "mail.rate", "too many requests, slow down")
    items = mail_attachments.load(r["attach_json"])
    mail_attachments.touch_session(r["session_id"])
    d = mail_attachments.shim(card_id, uid, r["session_id"], items)
    return share_card.preview_response(*await share_card.render(d, index, variant))


@router.post("/cards/{card_id}/attachments")
async def add_attachment(card_id: str, request: Request, p: Principal = Depends(require_principal)):
    """Attach one file from the person's device to their own editable card: the raw bytes as the body (`application/octet-stream`), the
    name percent-encoded in `X-Filename`. The size is capped while it streams (the mailbox limits, `MAIL_ATTACH_MAX_MB`), the file is
    scanned by the attachment gate before it is accepted, and the answer is the card, as `GET` returns it."""
    uid = mail_card.require_person(p)
    _check_id(card_id)
    mail_card._get_row(card_id, uid)                         # the person's own card, before a single byte is read
    if not af.rate_ok("mailup:" + uid, 30):
        raise ApiError(429, "mail.rate", "too many files at once, slow down")
    name = unquote(request.headers.get("x-filename", ""))[:200].strip()
    if not name:
        raise ApiError(422, "mail.attach_name", "the file needs a name (X-Filename)")
    cap = mail_attachments.max_total_bytes()
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > cap:
        raise ApiError(413, "mail.attach_size", "the file is over the attachment limit")
    buf, n = [], 0
    async for chunk in request.stream():
        n += len(chunk)
        if n > cap:
            raise ApiError(413, "mail.attach_size", "the file is over the attachment limit")
        buf.append(chunk)
    return {"card": await mail_card.add_upload(uid, card_id, name, b"".join(buf))}


@router.delete("/cards/{card_id}/attachments/{index}")
async def remove_attachment(card_id: str, index: int, p: Principal = Depends(require_principal)):
    """Take away a file the person added to their card."""
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return {"card": await mail_card.remove_attachment(uid, card_id, index)}


@router.post("/cards/{card_id}/check")
async def check(card_id: str, req: CheckIn, p: Principal = Depends(require_principal)):
    uid = mail_card.require_person(p)
    _check_id(card_id)
    r = mail_card._get_row(card_id, uid)
    boxes = await mail_card.person_boxes(uid)
    acc = next((a for a in boxes if a.name == (req.account or r["account"])), None)
    addrs = mail_card._addresses(req.to, "To") + mail_card._addresses(req.cc, "Cc") + mail_card._addresses(req.bcc, "Bcc")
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
    when = req.when.model_dump(exclude_none=True) if req.when else None
    return {"card": await mail_card.send(uid, card_id, req.nonce, req.mode, _fields(req.fields), req.account, when)}


@router.post("/cards/{card_id}/cancel")
async def cancel(card_id: str, req: UndoIn, p: Principal = Depends(require_principal)):
    """`scheduled` -> `draft`: zero provider calls."""
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return {"card": await mail_card.cancel(uid, card_id, req.nonce)}


@router.post("/cards/{card_id}/discard")
async def discard(card_id: str, req: UndoIn, p: Principal = Depends(require_principal)):
    """Throw a draft away: the Gmail copy first, then the card."""
    uid = mail_card.require_person(p)
    _check_id(card_id)
    return await mail_card.discard(uid, card_id, req.nonce)


@router.get("/send-status")
async def send_status(p: Principal = Depends(require_principal)):
    """The kill switch as the person sees it (`off` | `dry_run` | `live`; unset reads as `live` for IMAP/SMTP, `off` for Gmail)."""
    mail_card.require_person(p)
    from .mailclient.send import switch
    return {"mode": switch.mode(), "gmail_mode": switch.mode(type("A", (), {"source": "google"})())}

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

