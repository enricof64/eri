# SPDX-License-Identifier: MPL-2.0
"""`GET|POST /v1/mail/mailboxes/{mailbox}/messages/{mid}/unsubscribe` (ERI Mail M9 slice 4). The GET only SHOWS what the message's own
headers offer; the POST is the person's click on ONE named method for ONE message. Person-only like every mail route, rate limited,
off (404 `mail.unsubscribe_disabled`) unless `MAIL_UNSUBSCRIBE_ENABLED`. See `unsub.py` for the rules."""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import compose as C, service as V, unsub as U
from .routes_common import _box, _check_ref, _guard, _person, _rate

log = logging.getLogger("brain-assist.mail")
router = APIRouter()


def _on() -> None:
    if not U.enabled():
        raise ApiError(404, "mail.unsubscribe_disabled", "the unsubscribe assistant is not enabled on this server")


async def _headers(box: Any, mid: str):
    m = await _guard(V._message(box, mid))
    return {k.lower(): v for k, v in (m.headers or {}).items()}, m


@router.get("/mailboxes/{mailbox}/messages/{mid}/unsubscribe")
async def unsubscribe_offer(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _on()
    _rate(uid, "unsub", 120)
    box = await _box(uid, mailbox)
    h, m = await _headers(box, _check_ref(mid))
    return {**U.offer(h), "sender": m.envelope.from_addr, "list_id": h.get("list-id", "")[:200]}


class UnsubIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: str = Field(..., max_length=12)                 # one_click | mailto


async def _audit(box: Any, mid: str, method: str, outcome: str) -> None:
    try:
        st = await asyncio.to_thread(V._open_store, box)
        if st is not None:
            await asyncio.to_thread(st.audit_actions, [("unsubscribe", mid, method, "person", outcome)])
    except Exception:  # noqa: BLE001 - an audit problem never turns a done action into an error
        log.warning("mail unsubscribe: audit row not written")


@router.post("/mailboxes/{mailbox}/messages/{mid}/unsubscribe")
async def unsubscribe_do(mailbox: str, mid: str, req: UnsubIn, p: Principal = Depends(require_principal)):
    """`one_click`: the server POSTs the fixed body to the https address of the header and says what the sender answered.
    `mailto`: a DRAFT card to the list's address (the person reads and sends it like any message); nothing leaves here."""
    uid = _person(p)
    _on()
    _rate(uid, "unsub_do", 20)
    mid = _check_ref(mid)
    box = await _box(uid, mailbox)
    h, m = await _headers(box, mid)
    parsed = U.parse(h)
    if req.method == "one_click":
        if not parsed["one_click"]:
            raise ApiError(409, "mail.unsubscribe_unavailable", "this message does not offer a one-click unsubscribe")
        try:
            out = await U.one_click(parsed["https"])
        except U.Refused as e:
            await _audit(box, mid, "one_click", "refused")
            raise ApiError(409, e.code, str(e)) from None
        await _audit(box, mid, "one_click", out["status"])
        return {"method": "one_click", "host": parsed["host"], **out}
    if req.method == "mailto":
        if not parsed["mailto"]:
            raise ApiError(409, "mail.unsubscribe_unavailable", "this message offers no address to write to")
        try:
            card = await C.unsubscribe_card(uid, box, mid, parsed["mailto"]["to"], parsed["mailto"]["subject"])
        except C.ComposeError as e:
            raise ApiError(e.status, e.code, str(e)) from None
        await _audit(box, mid, "mailto", "drafted")
        return {"method": "mailto", **card}
    raise ApiError(422, "mail.unsubscribe_bad_method", "method: one_click or mailto")
