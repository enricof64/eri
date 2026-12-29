# SPDX-License-Identifier: MPL-2.0
"""`/v1/crews` (SPEC §854): CRUD of a person's crews, the templates, a run and its live view. 404 `crews.off` when off."""
from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from typing import Any, Deque, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from .. import bgtasks, spaces
from . import hub_templates
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import enabled, gate, model, remote_slot, runner, store

router = APIRouter(prefix="/v1/crews")
_DIRECT: Dict[str, Deque[float]] = defaultdict(deque)            # a person's direct messages to members, last minute


class CrewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = None
    description: Optional[str] = None
    project_id: Optional[str] = None
    lead: Optional[Dict[str, Any]] = None
    slots: Optional[list] = None
    flow: Optional[Dict[str, Any]] = None
    max_parallel: Optional[int] = None
    autonomy: Optional[str] = None


class GateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: str                      # which member's gate (a run may have several open)
    since: float                   # the moment that gate opened, as the run view showed it: a stale answer decides nothing
    decision: str
    comment: Optional[str] = None


class DirectBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    goal: str
    conversation_id: Optional[str] = None


def need() -> None:
    if not enabled():
        raise ApiError(404, "crews.off", "crews are not enabled on this server")


def _who(p: Principal):
    return str(spaces.person(p) or p.user_id), spaces.space_id(p)


def _model_ok(p: Principal):
    from ..agents import service as svc
    return lambda m: svc.model_ok(m, p)


def _crew(p: Principal, cid: str) -> Dict[str, Any]:
    c = store.get(*_who(p), cid)
    if c is None:
        raise ApiError(404, "crews.not_found", "crew not found")
    return c


def _strong(p: Principal, crew: Dict[str, Any]) -> None:
    """A crew that drives a machine or runs a member automatically is created, changed, confirmed and started only from the
    person's own browser or app (SPEC §854.4): never a LAN identity, an agent's token or a machine token."""
    if model.needs_strong_caller(crew):
        remote_slot.require_driver(p)


def _view(p: Principal, c: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The crew as clients see it: the stored fingerprint stays server side; `auto_confirm` says what the person must do."""
    c = runner.sealed(p, dict(c or {}))
    conf = c.pop("auto_confirmed", None) or {}
    c["auto_confirm"] = {"needed": model.needs_auto_confirm(c), "confirmed": model.confirmed({**c, "auto_confirmed": conf}),
                         "by": conf.get("by"), "at": conf.get("at")}
    c.pop("_digests", None)
    return c


@router.get("/templates")
async def templates(lang: Optional[str] = None, p: Principal = Depends(require_principal)):
    """The gallery: the Hub's texts in English, auto-translated into `lang` when it is cached (SPEC §854.18)."""
    need()
    return {"templates": await hub_templates.listing((lang or "")[:16] or None)}


@router.get("/modes")
async def modes(runs_on: Optional[str] = None, p: Principal = Depends(require_principal)):
    """The picker's data (SPEC §854.10): the agents the person may use, each with where it runs (`chat`|`code`) and its
    one-line summary: what a «mode» list in ERI Code or a crew's slot editor shows. Same visibility rules as a chat with the agent."""
    need()
    if runs_on not in (None, "chat", "code"):
        raise ApiError(422, "agents.runs_on_invalid", "runs_on: chat or code")
    from ..agents import consult
    out = []
    for a in consult.consultable(p):
        on = "code" if (a.get("meta") or {}).get("runs_on") == "code" else "chat"
        if runs_on and on != runs_on:
            continue
        out.append({"id": a["id"], "name": a.get("name") or "", "summary": consult.summary_of(a), "runs_on": on})
    return {"modes": out}


@router.get("")
async def list_crews(project_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    need()
    return {"crews": [_view(p, c) for c in store.list_for(*_who(p), project_id=project_id)]}


@router.post("", status_code=201)
async def create_crew(body: CrewBody, p: Principal = Depends(require_principal)):
    need()
    data = body.model_dump(exclude_none=True)
    if "autonomy" not in data:                       # SPEC §857: the person's default level for a new crew
        from .. import safety_settings
        data["autonomy"] = safety_settings.effective(_who(p)[0])["default_autonomy"]
    f = model.clean(data, _model_ok(p))
    _strong(p, f)
    return _view(p, store.create(*_who(p), f))


@router.get("/runs/{job}")
async def get_run(job: str, p: Principal = Depends(require_principal)):
    """The live view: the job's status and each member's state, output and steps."""
    need()
    r = bgtasks.get(job)
    if not bgtasks.visible_to(r, p) or r.get("origin") != bgtasks.ORIGIN_CREW:
        raise ApiError(404, "crews.run_not_found", "run not found")
    try:
        meta = json.loads(r.get("meta") or "{}")
    except ValueError:
        meta = {}
    return {"job": bgtasks._public(r, full=True),
            "progress": {k: meta.get(k) for k in ("slots", "round", "approved", "gate", "gates", "direct")},
            **({"stop_cause": meta["stop_cause"]} if meta.get("stop_cause") else {}), "gate_open": bool(gate.pending(job))}


@router.post("/runs/{job}/gate")
async def decide_gate(job: str, body: GateBody, p: Principal = Depends(require_principal)):
    """Approve or reject the output a run is waiting on (SPEC §854.11). The run's owner only; a member's sub-turn has no way here."""
    need()
    r = bgtasks.get(job)
    if not bgtasks.visible_to(r, p) or r.get("origin") != bgtasks.ORIGIN_CREW:
        raise ApiError(404, "crews.run_not_found", "run not found")
    if body.decision not in ("approve", "reject"):
        raise ApiError(422, "crews.gate_decision", "decision: approve or reject")
    res = gate.decide(job, body.slot, body.since, body.decision, body.comment or "")
    if res == "stale":
        raise ApiError(409, "crews.gate_stale", "that answer is for a gate that is no longer the open one: look at the run again")
    if res != "ok":
        raise ApiError(409, "crews.gate_closed", "nothing is waiting for you on this run (answered, timed out or finished)")
    return {"ok": True}


@router.post("/runs/{job}/members/{slot}/message")
async def message_member(job: str, slot: str, body: DirectBody, p: Principal = Depends(require_principal)):
    """Open one member and write to it directly (SPEC §854.13). The exchange is recorded in the run (`direct`), and the lead is told at the end."""
    need()
    r = bgtasks.get(job)
    if not bgtasks.visible_to(r, p) or r.get("origin") != bgtasks.ORIGIN_CREW:
        raise ApiError(404, "crews.run_not_found", "run not found")
    try:
        meta = json.loads(r.get("meta") or "{}")
    except ValueError:
        meta = {}
    if r.get("status") in ("done", "failed"):
        raise ApiError(409, "crews.run_finished", "this run is over: start a new one to give the team more to do")
    who = str(spaces.person(p) or p.user_id)
    q, now = _DIRECT[who], time.time()
    while q and q[0] < now - 60:
        q.popleft()
    if len(q) >= 10:
        raise ApiError(429, "crews.too_many", "too many messages to members: wait a minute")
    q.append(now)
    crew = _crew(p, str(meta.get("crew_id") or ""))
    text = body.text.strip()
    if not text or len(text) > 4000:
        raise ApiError(422, "crews.direct_text", "a message is 1 to 4000 characters")
    out = ((meta.get("slots") or {}).get(slot) or {}).get("text") or ""
    reply = await runner.talk(p, crew, slot, text, out)
    row = bgtasks.get(job) or r
    try:
        cur = json.loads(row.get("meta") or "{}")
    except ValueError:
        cur = {}
    cur["direct"] = (cur.get("direct") or [])[-19:] + [{"slot": slot, "text": text[:1000], "reply": reply, "at": time.time()}]
    bgtasks.save_meta(job, cur, int(row.get("steps") or 0))
    return {"reply": reply}


@router.post("/{cid}/confirm-auto")
async def confirm_auto(cid: str, p: Principal = Depends(require_principal)):
    """The ONE confirmation of a crew's semi_auto/full_auto levels (SPEC §854.2): it covers the crew as it is now; changing a
    member, a prompt, a model, a machine, a level or the flow makes it necessary again. Never sent by a crew member."""
    need()
    crew = _crew(p, cid)
    remote_slot.require_driver(p)    # always: this is the consent itself
    if not model.needs_auto_confirm(crew):
        raise ApiError(409, "crews.auto_confirm_not_needed", "no coding or remote slot of this crew runs semi-auto or full-auto")
    store.confirm(*_who(p), cid, str(spaces.person(p) or p.user_id), model.fingerprint(runner.sealed(p, crew)))
    return _view(p, _crew(p, cid))


@router.get("/{cid}")
async def get_crew(cid: str, p: Principal = Depends(require_principal)):
    need()
    return _view(p, _crew(p, cid))


@router.patch("/{cid}")
async def patch_crew(cid: str, body: CrewBody, p: Principal = Depends(require_principal)):
    need()
    cur = _crew(p, cid)
    f = model.clean(body.model_dump(exclude_none=True), _model_ok(p), base=cur)
    _strong(p, cur)                  # changing a crew that is automatic or remote: from the person's own client, before and after
    _strong(p, f)
    return _view(p, store.update(*_who(p), cid, f) or _crew(p, cid))


@router.delete("/{cid}")
async def delete_crew(cid: str, p: Principal = Depends(require_principal)):
    need()
    if not store.archive(*_who(p), cid):
        raise ApiError(404, "crews.not_found", "crew not found")
    return {"ok": True}


@router.post("/{cid}/runs", status_code=202)
async def start_run(cid: str, body: RunBody, p: Principal = Depends(require_principal)):
    need()
    crew = _crew(p, cid)
    _strong(p, crew)
    runner.preflight(p, crew)                      # refuse now, before a job exists
    goal = body.goal.strip()
    if not goal:
        raise ApiError(422, "crews.goal", "a crew needs a goal")
    row = bgtasks.enqueue(p, f"{crew['name']}: {goal[:300]}", origin=bgtasks.ORIGIN_CREW,
                          conversation_id=body.conversation_id,
                          meta={"crew_id": cid, "goal": goal, "client": ""})
    return {"job": row["id"], "status": row.get("status", "queued")}
