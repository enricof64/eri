# SPDX-License-Identifier: MPL-2.0
"""The agents' mailboxes, read only (SPEC §941.5F, §941.8). Person-only like every route of ERI Mail, and nothing here changes anything:
three GETs. Approving or rejecting a reply draft, confirming an archive and answering an approval card stay where they are
(`/v1/mail/profiles-drafts/{id}/approve|reject`, the approvals): the page links to them and calls those routes, it adds no write route.

`GET /agents` answers 404 `mail.no_agents` when the person has no agent mailbox to see: that is the capability probe the page uses, so an
install without agent mail never shows the screen.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query

from .. import mail_agent_ledger as ledger
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import agents as AG
from .routes_common import _box, _check_ref, _guard, _person, _rate

router = APIRouter()
_ID = r"^[a-z]{3,10}:[A-Za-z0-9_.@-]{1,80}$"


@router.get("/agents")
async def list_agents(p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "agents", 120)
    sc = await AG.scope_of(p, uid)
    agents = await AG.agents_for(sc)
    if not agents:
        raise ApiError(404, "mail.no_agents", "there is no agent mailbox to show")
    return {"agents": agents, "mode": AG._mode(), "retention_days": ledger.RETENTION_S // 86400, "filters": list(AG.FILTERS)}


@router.get("/agents/{agent_id}/timeline")
async def agent_timeline(agent_id: str, outcome: str = Query("", max_length=12), before: Optional[float] = Query(None, ge=0),
                         limit: int = Query(50, ge=1, le=100), p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "agents", 120)
    import re
    if not re.match(_ID, agent_id) or (outcome and outcome not in AG.FILTERS):
        raise ApiError(404, "mail.no_agents", "there is no such agent mailbox")
    sc = await AG.scope_of(p, uid)
    mine = {a["id"] for a in await AG.agents_for(sc)}
    if agent_id not in mine:
        raise ApiError(404, "mail.no_agents", "there is no such agent mailbox")           # another person's agent looks exactly like none
    return AG.timeline(sc, [agent_id], outcome=outcome, before=before, limit=limit)


@router.get("/agents/{agent_id}/entries/{entry_id}")
async def agent_entry(agent_id: str, entry_id: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    _rate(uid, "agents", 120)
    import re
    if not re.match(_ID, agent_id) or not re.fullmatch(r"[0-9a-f]{24}", entry_id):
        raise ApiError(404, "mail.no_agents", "there is no such entry")
    sc = await AG.scope_of(p, uid)
    out = await AG.entry_view(sc, entry_id)
    if out is None or out["agent"] != agent_id:
        raise ApiError(404, "mail.no_agents", "there is no such entry")
    out["can_decide"] = bool(sc.profile_owner)          # the approve and reject routes of the profiles need a feature owner: an administrator who is not one would only get a refusal
    return out


async def _audit_box(p: Principal, mailbox: str):
    uid = _person(p)
    _rate(uid, "agents", 120)
    box = await _box(uid, mailbox, read=True)
    if not box.is_agent:                                  # only the agents' mailboxes have a decision log
        raise ApiError(404, "mail.not_found", "not found")
    return box, await AG.scope_of(p, uid)


@router.get("/mailboxes/{mailbox}/threads/{tid}/agent-audit")
async def thread_agent_audit(mailbox: str, tid: str, p: Principal = Depends(require_principal)):
    """What the agent did with each received message of one conversation: `{audit: {message id: {decision, reason_code, reason, spam, trust,
    needs_you, summary, answered, reply_id, draft}}}`. Read only; `handled: false` rows say the agent has not looked at it yet."""
    from . import service as V
    box, sc = await _audit_box(p, mailbox)
    envs = await _guard(V.backend_for(box).thread(_check_ref(tid)))
    return {"audit": await _guard(AG.audit_view(sc, box, envs))}


@router.get("/mailboxes/{mailbox}/messages/{mid}/agent-audit")
async def message_agent_audit(mailbox: str, mid: str, p: Principal = Depends(require_principal)):
    from . import service as V
    box, sc = await _audit_box(p, mailbox)
    envs = await _guard(V.backend_for(box).thread(_check_ref(mid)))
    got = await _guard(AG.audit_view(sc, box, envs))
    if mid not in got:
        raise ApiError(404, "mail.not_found", "not found")
    return {"audit": got[mid]}


COMPACT = ("handled", "decision", "reason_code", "needs_you", "replied", "spam", "trust")


@router.get("/mailboxes/{mailbox}/agent-audit")
async def list_agent_audit(mailbox: str, p: Principal = Depends(require_principal)):
    """The decision of the agent for the newest received messages of the mailbox (the list's chip and filter): `{audit: {message id: {handled,
    decision, reason_code, needs_you, replied, spam, trust}}}`. No texts: the full record is the per-conversation route."""
    from . import service as V
    from . import backend as B
    box, sc = await _audit_box(p, mailbox)
    page = await _guard(V.backend_for(box).list(B.Scope(container=None), None, 100))
    got = await _guard(AG.audit_view(sc, box, list(page.items)))
    return {"audit": {mid: {k: a[k] for k in COMPACT if k in a} for mid, a in got.items()}}
