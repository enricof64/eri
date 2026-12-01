# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /v1/agents/roster` and `POST /v1/agents/{id}/home` (SPEC §425).

Included BEFORE the agents router: `/v1/agents/roster` would otherwise be read as the agent id «roster». Both
routes answer 404 while their flag is off, and only ever show the caller's own agents in the caller's own space."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..history import service as history
from . import caps, home, roster
from . import service as svc

router = APIRouter(prefix="/v1/agents")


def _schedules(p: Principal) -> List[Dict[str, Any]]:
    from ..schedules import routes as sroutes
    from ..schedules import store as sstore
    sp = getattr(p, "space", None)
    rows = sstore.list_for(p.user_id) if sp is None else [s for s in sstore.list_for(p.user_id, sp.id)
                                                          if sroutes._in_space(s, p)]
    return rows


@router.get("/roster")
async def get_roster(p: Principal = Depends(require_principal)):
    if not caps.roster_enabled():
        raise ApiError(404, "agents.roster_off", "the agent roster is not enabled on this server")
    from .. import spaces
    from ..schedules import store as sstore
    acc = await history.access(p)
    st = svc.store()
    me, sid = str(spaces.person(p) or p.user_id), spaces.space_id(p)
    mine = _schedules(p)
    pend: Dict[str, int] = {}
    for r in st.proposals(status="pending", limit=300, owners=list(acc.owners)):
        if str(r.get("person") or r["owner"]) == me and (r.get("space_id") or None) == sid:
            pend[r["agent_id"]] = pend.get(r["agent_id"], 0) + 1
    from ..tickets import handoff
    out = []
    for a in st.list(acc.scoped("mine"), include_public=False, archived=False, space_id=acc.space_id):
        mine_a = [s for s in mine if (s.get("agent_id") or "") == a["id"]]
        ids = [s["id"] for s in mine_a]
        running = (sstore.rows(f"SELECT * FROM schedule_runs WHERE status='running' AND schedule_id IN "
                               f"({','.join('?' * len(ids))})", tuple(ids)) if ids else [])
        last = None
        for s in mine_a:
            for r in sstore.runs_for(s["id"], 1):
                if r.get("status") not in ("queued", "running", "missed") and \
                        (last is None or (r.get("created") or 0) > (last.get("created") or 0)):
                    last = r
        out.append(roster.entry(a, owner=p.user_id, space_id=sid, person=me, schedules=mine_a, running=running,
                                proposals=pend.get(a["id"], 0), can_edit=svc.can_edit(a, acc), last_run=last))
        # SPEC §434: the way to this agent's board, only with the hand-off record on and in a work space
        link = handoff.board_url(sid, a["id"]) if sid else None
        if link:
            out[-1]["space_id"], out[-1]["board_url"] = sid, link
    return {"agents": out}


@router.post("/{aid}/home")
async def open_home(aid: str, p: Principal = Depends(require_principal)):
    if not caps.home_enabled():
        raise ApiError(404, "agents.home_off", "the agent home channel is not enabled on this server")
    acc = await history.access(p)
    a = svc.usable(aid, acc)
    return await home.open_home(p, a, acc)
