# SPDX-License-Identifier: MPL-2.0
"""`/v1/mail/…` the agents page and Explain (M6; contract in docs/dev/eri-mail-ai-api.md). Both are behind a switch that is OFF by default
(`MAIL_AI_AGENTS_PAGE`, `MAIL_AI_EXPLAIN`: a route whose switch is off answers 404 `mail.feature_off`). Person-only like every route of ERI
Mail; another person's mailbox is a 404. Everything here PROPOSES or explains: the only writes are the person's own decisions in the sealed
store (ids only), and no route sends, moves, deletes or marks mail. Approving or rejecting an agent's reply draft is NOT here: it stays on
the existing owner routes (`/v1/mail/profiles-drafts/{id}/approve|reject`) that the screen calls."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from .ai import agentsview as AV, explain as EX, flags
from .routes_ai import _auth
from .routes_common import _box, _check_ref, _guard, _person, _rate

router = APIRouter()


@router.get("/ai/features")
async def ai_features(p: Principal = Depends(require_principal)):
    """Which of the two screens this server has switched on: the web client asks before it shows them."""
    uid = _person(p)
    _rate(uid, "ai", 120)
    return flags.snapshot()


async def _items(box: Any, ids: List[Any]) -> List[Dict[str, Any]]:
    from . import service as V
    items = []
    for mid in ids:
        m = await _guard(V._message(box, _check_ref(str(mid))))
        e, h = m.envelope, {k.lower(): v for k, v in (m.headers or {}).items()}
        items.append({"id": e.id, "from_name": e.from_name, "from_addr": e.from_addr, "subject": e.subject, "text": (V.body_of(m)[0] or e.snippet)[:2400],
                      "list_id": h.get("list-id", ""), "list_unsubscribe": h.get("list-unsubscribe", ""), "auth": _auth(h),
                      "reply_to": (h.get("reply-to") or "").split("<")[-1].rstrip(">").strip(), "is_contact": False, "replied_before": False})
    return items


@router.get("/mailboxes/{mailbox}/ai/proposals")
async def get_proposals(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    flags.require("agents_page")
    _rate(uid, "ai", 120)
    return AV.proposals(uid, await _box(uid, mailbox))


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_ids: list = Field(..., min_length=1, max_length=25)


@router.post("/mailboxes/{mailbox}/ai/proposals/refresh")
async def post_refresh(mailbox: str, req: RefreshIn, p: Principal = Depends(require_principal)):
    """Scan up to 25 messages (cached verdicts are free; background lane; hourly token budget) and remember what was found for the page."""
    uid = _person(p)
    flags.require("agents_page")
    _rate(uid, "ai-gen", 20)
    box = await _box(uid, mailbox)
    return await AV.refresh(uid, box, await _items(box, req.message_ids))


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(..., max_length=8)
    target: str = Field(..., max_length=120, pattern=r"^[A-Za-z0-9_.:~=-]+$")
    decision: str = Field(..., max_length=10)


@router.post("/mailboxes/{mailbox}/ai/decisions")
async def post_decision(mailbox: str, req: DecisionIn, p: Principal = Depends(require_principal)):
    """The person's answer to one proposal. It records the answer and nothing else: a screening rule is created by the client through the
    existing rules routes (disabled, previewed first), never here."""
    uid = _person(p)
    flags.require("agents_page")
    _rate(uid, "ai", 60)
    return AV.decide(uid, await _box(uid, mailbox), req.kind, req.target, req.decision)


@router.get("/mailboxes/{mailbox}/ai/audit")
async def get_audit(mailbox: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    flags.require("agents_page")
    _rate(uid, "ai", 120)
    return AV.audit(uid, await _box(uid, mailbox))


class ExplainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(..., max_length=8)
    id: str = Field(..., max_length=300)


@router.post("/mailboxes/{mailbox}/ai/explain")
async def post_explain(mailbox: str, req: ExplainIn, p: Principal = Depends(require_principal)):
    """Why ERI labelled a message or proposed a screening rule: evidence first, a local model only phrases it, quotations are checked."""
    uid = _person(p)
    flags.require("explain")
    _rate(uid, "ai-gen", 30)
    box = await _box(uid, mailbox)
    if req.kind == "message":
        item = (await _items(box, [req.id]))[0]
        return await EX.explain_message(uid, box, item)
    if req.kind == "screen":
        s = AV.find_screen(uid, box, req.id)
        if s is None:
            raise ApiError(404, "mail.not_found", "not found")
        return EX.explain_screen(s)
    raise ApiError(422, "mail.ai_decision", "kind is message or screen")
