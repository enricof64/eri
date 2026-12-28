# SPDX-License-Identifier: MPL-2.0
"""Organise, compose and the AI assistant of the client (SPEC §941.7, §941.5E, §941.8). Person-only like every route of ERI Mail.

`actions` and `undo` reach the provider only through `write/actions.py` (three conditions: operator flag, the person's own switch for
the mailbox, the provider's scope). `compose` builds a card in the existing card store and returns `{card_id, nonce}`: the card's own
routes send. `assist` proposes text and changes nothing. A mutating call takes an `Idempotency-Key` header: the same key and the same
body within 24 hours returns the first answer, the same key with another body is `422 mail.idempotency_mismatch`.
"""
from __future__ import annotations

import asyncio
import re
import hashlib
import json
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field

from .. import mail_card
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import assist as AI, backend as B, compose as C, crypto, service as V
from .routes_common import _box, _check_ref, _guard, _person, _rate, with_extra
from .write import actions as W
from .write import propose as _propose  # noqa: F401  (registers the executor of an approved agent proposal)

router = APIRouter()
_IDEM: Dict[Tuple[str, str, str], Tuple[float, str, Any]] = {}
IDEM_TTL_S = 24 * 3600


def _idem(uid: str, scope: str, key: Optional[str], body: Any) -> Optional[Any]:
    """The first answer for this key, or None (and the call proceeds). A key reused with another body is refused."""
    if not key:
        return None
    now = time.time()
    for k in [k for k, v in _IDEM.items() if now - v[0] > IDEM_TTL_S]:
        _IDEM.pop(k, None)
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    hit = _IDEM.get((uid, scope, key[:80]))
    if hit is None:
        return None
    if hit[1] != h:
        raise ApiError(422, "mail.idempotency_mismatch", "this Idempotency-Key was used with a different request")
    return hit[2]


def _remember(uid: str, scope: str, key: Optional[str], body: Any, answer: Any) -> Any:
    if key:
        h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
        _IDEM[(uid, scope, key[:80])] = (time.time(), h, answer)
    return answer


def _werr(e: W.WriteError):
    return with_extra(e.status, e.code, str(e), **e.extra)


class OpIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str = Field(..., max_length=20)
    message_ids: List[str] = Field(..., min_length=1, max_length=200)
    target: Optional[str] = Field(None, max_length=300)


class ActionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ops: List[OpIn] = Field(..., min_length=1, max_length=20)
    idempotency_key: Optional[str] = Field(None, max_length=80)
    dry_run: bool = False                                  # what would be sent, nothing is sent or stored


@router.post("/mailboxes/{mailbox}/actions")
async def actions(mailbox: str, req: ActionsIn, p: Principal = Depends(require_principal),
                  idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    uid = _person(p)
    _rate(uid, "actions", 60)
    box = await _box(uid, mailbox)
    body = req.model_dump(exclude={"idempotency_key", "dry_run"})
    key = idempotency_key or req.idempotency_key
    prior = None if req.dry_run else _idem(uid, "actions:" + mailbox, key, body)
    if prior is not None:
        return prior
    st = await asyncio.to_thread(V._open_store, box)
    try:
        out = await W.apply(uid, mailbox, V.writer_for(box), V.backend_for(box), st, body["ops"], dry_run=req.dry_run, actor="person")
    except W.WriteError as e:
        return _werr(e)
    except crypto.StoreUnavailable:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available") from None
    if req.dry_run:
        return out
    V._CACHE.clear()
    return _remember(uid, "actions:" + mailbox, key, body, out)


class BulkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    op: str = Field(..., max_length=20)
    message_ids: List[str] = Field(..., min_length=1, max_length=W.BULK_MAX)
    target: Optional[str] = Field(None, max_length=300)
    confirm: bool = False                                  # false: only the count, nothing is touched
    confirm_mass: bool = False                             # above `MAIL_CLIENT_MASS_THRESHOLD` the run needs this too


@router.post("/mailboxes/{mailbox}/bulk")
async def bulk(mailbox: str, req: BulkIn, p: Principal = Depends(require_principal),
               idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key")):
    """Bulk organise (up to 2000 messages, one operation) behind the same opt-in as `actions`: `confirm:false` previews the count,
    `confirm:true` runs it in chunks of 200, each with its own undo id."""
    uid = _person(p)
    _rate(uid, "actions", 30)
    box = await _box(uid, mailbox)
    body = req.model_dump()
    prior = _idem(uid, "bulk:" + mailbox, idempotency_key, body) if req.confirm else None
    if prior is not None:
        return prior
    st = await asyncio.to_thread(V._open_store, box)
    try:
        out = await W.bulk(uid, mailbox, V.writer_for(box), V.backend_for(box), st, req.op, req.message_ids, req.target, confirm=req.confirm, confirm_mass=req.confirm_mass)
    except W.WriteError as e:
        return _werr(e)
    except crypto.StoreUnavailable:
        raise ApiError(503, "mail.store_unavailable", "the mail store is not available") from None
    if not req.confirm:
        return out
    V._CACHE.clear()
    return _remember(uid, "bulk:" + mailbox, idempotency_key, body, out)


@router.post("/mailboxes/{mailbox}/actions/{undo_id}/undo")
async def undo_action(mailbox: str, undo_id: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "actions", 60)
    box = await _box(uid, mailbox)
    st = await asyncio.to_thread(V._open_store, box)
    if st is None:
        raise ApiError(404, "mail.undo_missing", "this action can no longer be undone")
    try:
        out = await W.undo(uid, mailbox, V.writer_for(box), V.backend_for(box), st, undo_id)
    except W.WriteError as e:
        return _werr(e)
    V._CACHE.clear()
    return out


class ComposeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: str = Field("new", max_length=12)
    message_id: Optional[str] = Field(None, max_length=300)
    body: str = Field("", max_length=4000)                 # a proposal of the assistant the person accepted, placed above the quote
    subject: str = Field("", max_length=200)


@router.post("/mailboxes/{mailbox}/compose")
async def compose(mailbox: str, req: ComposeIn, p: Principal = Depends(require_principal)):
    """A card for new/reply/reply-all/forward, pre-filled by the server. The card's own routes check, rewrite, send (10 s undo) and save."""
    uid = _person(p)
    _rate(uid, "compose", 30)
    box = await _box(uid, mailbox)
    if box.is_file:
        raise ApiError(409, "mail.file_readonly", "an archive from a file has no address to write from")
    try:
        return await _guard(C.build(uid, box, req.mode, req.message_id, prefill_body=req.body, prefill_subject=req.subject))
    except C.ComposeError as e:
        raise ApiError(e.status, e.code, str(e)) from None


class CarryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str = Field(..., max_length=300)           # the message being forwarded


@router.post("/mailboxes/{mailbox}/cards/{card_id}/carry-attachments")
async def carry_attachments(mailbox: str, card_id: str, req: CarryIn, p: Principal = Depends(require_principal)):
    """The person tapped «add the original's files» on a forward: each file of the message is fetched, scanned and added to the card
    like a file they picked. Answer: `{card, attachments_skipped: [{name, why}]}` (what did not fit or was refused is named, the rest is there)."""
    uid = _person(p)
    _rate(uid, "compose", 30)
    box = await _box(uid, mailbox)
    if not re.match(r"^mc_[0-9a-f]{32}$", card_id):
        raise ApiError(404, "mail.card_missing", "unknown or expired card")
    try:
        return await _guard(C.carry_attachments(uid, box, card_id, _check_ref(req.message_id)))
    except C.ComposeError as e:
        raise ApiError(e.status, e.code, str(e)) from None


class InviteAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    response: str = Field(..., max_length=10)               # accept | decline | tentative
    organizer_confirmed: bool = False                       # the person saw «the organiser is not the sender» and still wants to answer


@router.post("/mailboxes/{mailbox}/messages/{mid}/invite/answer")
async def invite_answer(mailbox: str, mid: str, req: InviteAnswerIn, p: Principal = Depends(require_principal)):
    """A draft card that answers a calendar invitation (M9 1b). It sends nothing: the person reviews and sends the card with the card's
    own route. OFF (404 `mail.invites_disabled`) unless `MAIL_INVITE_ANSWERS_ENABLED` is on next to `MAIL_INVITES_ENABLED`."""
    uid = _person(p)
    _rate(uid, "compose", 30)
    box = await _box(uid, mailbox)
    try:
        return await _guard(C.invite_answer(uid, box, _check_ref(mid), req.response, organizer_confirmed=req.organizer_confirmed))
    except C.ComposeError as e:
        raise ApiError(e.status, e.code, str(e)) from None


class AssistIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    task: str = Field(..., max_length=12)
    message_id: Optional[str] = Field(None, max_length=300)
    thread_id: Optional[str] = Field(None, max_length=300)
    draft: str = Field("", max_length=8000)
    subject: str = Field("", max_length=200)
    instruction: str = Field("", max_length=400)


@router.post("/mailboxes/{mailbox}/assist")
async def assist(mailbox: str, req: AssistIn, p: Principal = Depends(require_principal)):
    """Proposals only: `{proposals[], model: {name, local}}`. Never sends, never changes the mailbox."""
    uid = _person(p)
    _rate(uid, "assist", 10)
    box = await _box(uid, mailbox)
    if req.task == "owed":
        st = await asyncio.to_thread(V._open_store, box)
        if st is None or not V._synced(st):
            raise ApiError(409, "mail.needs_index", "this needs the index of this mailbox")
        items, _c = await asyncio.to_thread(lambda: st.list(container="INBOX", view="needs_reply", limit=20))
        return {"proposals": [{"kind": "owed", "id": i["id"], "thread_id": i["thread_id"], "from": i["from"], "subject": i["subject"],
                               "date": i["date"]} for i in items], "model": None}
    if req.task not in AI.TASKS:
        raise ApiError(422, "mail.assist_task", "unknown task")
    ctx = ""
    if req.thread_id:
        t = await _guard(V.thread_view(box, req.thread_id.strip(), []))
        ctx = "\n\n".join(f"From: {m['from'].get('addr', '')}\nSubject: {m['subject']}\n{m.get('text') or m['snippet']}" for m in t["messages"][-6:])
    elif req.message_id:
        m = await _guard(V.message_view(box, req.message_id.strip()))
        ctx = f"From: {m['from'].get('addr', '')}\nSubject: {m['subject']}\n{m.get('text') or ''}"
    elif req.task in ("draft", "options", "summary"):
        raise ApiError(422, "mail.bad_ids", "say which message or conversation")
    return await AI.run(req.task, context=ctx, draft=req.draft, subject=req.subject, instruction=req.instruction,
                        ai_cloud=bool(box.audience["ai_cloud"]))
