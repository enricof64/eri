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
from .routes_common import _person, _rate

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
