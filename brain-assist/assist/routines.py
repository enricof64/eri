# SPDX-License-Identifier: AGPL-3.0-only
"""Project routines: scheduled task templates that create tickets and run with agents.

Routines (SPEC §106.2) are rows of the existing scheduler's table (`schedules`,
kind='routine') with a JSON ticket template: the same claimed slots, misfire
grace and recovery as every scheduled task, no second scheduler. Each run
creates a tracked ticket AS the member the routine runs as and, with an agent,
wakes it with the ticket (and its goal) as the task; the answer is posted on
the ticket as ERI's comment. A project in budget hard stop skips its runs.
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .auth import Principal, require_principal
from .errors import ApiError
from .schedules import runner, store
from .schedules.routes import ScheduleSpec, _agent_ok, _cron_of
from .work_hub import _PROJECT_RE, _project
from .work_hub import _in_space as _in_space_hub
from .tickets import client as tclient
from . import notify, spaces, work_budget

log = logging.getLogger("brain-assist.routines")

router = APIRouter(prefix="/v1/app")

#: `via` of what a routine writes (mem0-api records it in the events)
VIA = "eri:routine"
ERI = "agent:eri"                                   # tickets.ERI_ACTOR
MAX_PER_PROJECT = 20


# ── request models ──────────────────────────────────────────────────────────

class RoutineTemplate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: Optional[str] = Field(None, max_length=8000)
    labels: Optional[List[str]] = Field(None, max_length=20)
    goal_id: Optional[str] = Field(None, max_length=64)
    assignee: Optional[str] = Field(None, max_length=64)
    agent_id: Optional[str] = Field(None, max_length=64)


class RoutineIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    schedule: ScheduleSpec
    template: RoutineTemplate
    enabled: bool = True


class RoutinePatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    schedule: Optional[ScheduleSpec] = None
    template: Optional[RoutineTemplate] = None
    enabled: Optional[bool] = None


# ── helpers ─────────────────────────────────────────────────────────────────

def _guard(p: Principal) -> Dict[str, Any]:
    c = runner.cfg()
    if not c["enabled"]:
        raise ApiError(503, "routine.disabled", "routines are disabled on this server")
    if p.unrestricted:
        raise ApiError(403, "routine.forbidden", "an 'all' token is not a person")
    sp = getattr(p, "space", None)
    if sp is None:
        raise ApiError(403, "routine.work_only", "routines are only in work spaces")
    return c


async def _project_ok(space_id: str, project_id: str, who: str) -> None:
    """The project exists in the space and the person reads it (else 404)."""
    if not _PROJECT_RE.fullmatch(project_id or ""):
        raise ApiError(404, "project.not_found", "project not found")
    await _project(space_id, project_id, who)


async def _can_edit(p: Principal, space_id: str, project_id: str) -> bool:
    """Owner/admin, or a member whose ticket capability can_edit is true."""
    if spaces.manager(p):
        return True
    who = spaces.person(p)
    try:
        from .work_hub import _call
        result = await _call(who, "GET", tclient.space_path(space_id, "projects", project_id, "goals"))
        return (result or {}).get("can_edit", False)
    except ApiError:
        return False


def _iso_utc(t: Optional[float]) -> Optional[str]:
    if t is None:
        return None
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def public_routine(r: Dict[str, Any]) -> Dict[str, Any]:
    """Routine view per contract (SPEC §106.2)."""
    template = r.get("template") or {}
    return {
        "id": r["id"],
        "name": r["name"],
        "schedule": r.get("spec", {}),
        "cron": r["cron"],
        "enabled": bool(r.get("enabled", 1)),
        "next_run": _iso_utc(r.get("next_run")),
        "last_run_at": _iso_utc(r.get("last_run_at")),
        "last_status": r.get("last_status"),
        "last_error": r.get("last_error"),
        "last_ticket": r.get("last_result"),  # ticket key stored in result
        "template": {
            "title": template.get("title", ""),
            "body": template.get("body", ""),
            "labels": template.get("labels", []),
            "goal_id": template.get("goal_id"),
            "assignee": template.get("assignee"),
            "agent_id": template.get("agent_id"),
        },
        "run_as": r.get("run_as"),
        "created_at": _iso_utc(r.get("created_at")),
    }


# ── execution ───────────────────────────────────────────────────────────────

def task_text(ticket: Dict[str, Any], tpl: Dict[str, Any]) -> str:
    """The agent's task: the ticket it was woken for and, when the ticket
    serves a goal, the goal as the «why» (SPEC §106.1)."""
    lines = [f"[Routine: a ticket was just created for this recurring work. Do it as far as read-only "
             f"tools allow, then write the outcome as a short report: it is posted on the ticket.]",
             f"{ticket.get('key') or ''} · {ticket.get('title') or tpl.get('title') or ''}".strip(" ·")]
    body = str(ticket.get("body") or tpl.get("body") or "").strip()
    if body:
        lines += ["", body[:6000]]
    goal = ticket.get("goal") or {}
    if goal.get("title"):
        lines += ["", f"Obiettivo del progetto (il perché): {goal['title']}"]
        if goal.get("description"):
            lines.append(str(goal["description"])[:1500])
    return "\n".join(lines)


async def _push(sch: Dict[str, Any], title: str, body: str, deep_link: str) -> Optional[bool]:
    try:
        who, space = runner.notify_target(sch)
        res = await notify.notify(who, {"title": title[:80], "body": body, "type": "system",
                                        "deep_link": deep_link},
                                  category="job", source="schedule", **({"space": space} if space else {}))
        return bool(res.delivered)
    except Exception:  # noqa: BLE001
        log.exception("routine %s: notification failed", sch["id"])
        return False


def _finish(rid: str, sch: Dict[str, Any], status: str, *, ticket: Optional[str] = None,
            error: Optional[str] = None, model: Optional[str] = None, notified: Optional[bool] = None,
            cid: Optional[str] = None) -> Dict[str, Any]:
    fin = time.time()
    store.update_run(rid, {"status": status, "finished": fin, "result": ticket, "error": error,
                           "model": model, "notified": notified, "conversation_id": cid})
    fields: Dict[str, Any] = {"last_run_at": fin, "last_status": status, "last_error": error}
    if ticket:
        fields["last_result"] = ticket
    store.update(sch["id"], fields, touch=False)
    store.prune()
    return store.get_run(rid) or {}


async def execute(rid: str, sch: Dict[str, Any], now: float) -> Dict[str, Any]:
    """One run of a routine (SPEC §106.2): the budget's hard stop, the ticket
    from the template AS the member it runs as, then the agent if one is set.
    Never raises."""
    space_id, project_id = sch.get("space_id") or "", sch.get("project_id") or ""
    who = sch.get("run_as") or sch["owner"]
    tpl = sch.get("template") or {}
    name = sch.get("name") or ""
    reason = work_budget.blocked(space_id, project_id)
    if reason:
        n = await _push(sch, f"Routine saltata: {name}", reason,
                        f"brain://work/{space_id}/projects/{project_id}")
        return _finish(rid, sch, "skipped", error=reason, notified=n)
    agent_id = tpl.get("agent_id")
    assignee = tpl.get("assignee") or (ERI if agent_id else None)
    payload = {"title": tpl.get("title") or name, "body": tpl.get("body") or "",
               "labels": list(tpl.get("labels") or []),
               **({"goal_id": tpl["goal_id"]} if tpl.get("goal_id") else {}),
               **({"assignee": assignee} if assignee else {})}
    try:
        from .auth import current_scope
        p = await current_scope(runner.principal_of(sch))     # the member's rights of NOW
        ticket = await tclient.call("POST", tclient.space_path(space_id, "projects", project_id, "tickets"),
                                    as_user=who, via=VIA, headers={"Idempotency-Key": f"routine-{rid}"},
                                    json=payload)
    except ApiError as e:
        error = f"{e.code}: {e.message}"
        n = await _push(sch, f"Routine non riuscita: {name}", f"Ticket non creato ({error}).",
                        f"brain://work/{space_id}/projects/{project_id}")
        return _finish(rid, sch, "failed", error=error, notified=n)
    except Exception as e:  # noqa: BLE001
        log.exception("routine %s failed", sch["id"])
        return _finish(rid, sch, "failed", error=type(e).__name__)
    key, tid = ticket.get("key"), ticket.get("id")
    if not agent_id or not tid:
        return _finish(rid, sch, "ok", ticket=key)
    # The agent, woken the way scheduled tasks run (unattended read-only loop)
    c = runner.cfg()
    usage: Dict[str, Any] = {}
    model, cid, error = None, None, None
    try:
        agent = await runner.resolve_agent(p, agent_id)
        cid = runner.ensure_conversation(sch)
        limit = min(float(sch.get("max_runtime_s") or c["default_runtime"]), c["max_runtime"])
        text, _steps, _used, model = await asyncio.wait_for(
            runner._loop(p, {**sch, "prompt": task_text(ticket, tpl), "last_result": None}, agent, c, cid,
                         usage=usage), timeout=limit)
        if text:
            await tclient.call("POST", tclient.space_path(space_id, "tickets", tid, "comments"),
                               as_user=who, via=VIA, json={"body": text[:8000], "as_eri": True})
        else:
            error = "agent: empty answer"
    except asyncio.TimeoutError:
        error = "agent: timeout"
    except ApiError as e:
        error = f"agent: {e.code}"
    except Exception as e:  # noqa: BLE001
        log.exception("routine %s: agent run failed", sch["id"])
        error = f"agent: {type(e).__name__}"
    if usage:
        work_budget.record(space_id, project_id, "routine", rid, model or c["model"],
                           int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0),
                           cache_read=int(usage.get("cache_read_input_tokens") or 0),
                           cache_write=int(usage.get("cache_creation_input_tokens") or 0),
                           seconds=float(usage.get("ms") or 0) / 1000, person=who)
    # the ticket exists either way: the run is ok, an agent failure is its error
    return _finish(rid, sch, "ok", ticket=key, error=error, model=model, cid=cid)


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("/spaces/{space_id}/projects/{project_id}/routines")
async def list_routines(space_id: str, project_id: str,
                        p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    c = _guard(p)
    who = _in_space_hub(p, space_id)
    await _project_ok(space_id, project_id, who)
    routines = store.routines_for(space_id, project_id)
    can_edit = await _can_edit(p, space_id, project_id)
    return {
        "routines": [public_routine(r) for r in routines],
        "can_edit": can_edit,
    }


@router.post("/spaces/{space_id}/projects/{project_id}/routines", status_code=201)
async def create_routine(space_id: str, project_id: str,
                        req: RoutineIn,
                        p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    c = _guard(p)
    who = _in_space_hub(p, space_id)
    await _project_ok(space_id, project_id, who)
    can_edit = await _can_edit(p, space_id, project_id)
    if not can_edit:
        raise ApiError(403, "routine.forbidden", "you cannot edit routines in this project")

    # Check limit
    existing = store.routines_for(space_id, project_id)
    if len(existing) >= MAX_PER_PROJECT:
        raise ApiError(409, "routine.limit", "at most 20 routines per project")

    # Template and schedule are already validated by Pydantic
    title = req.template.title.strip()
    body = (req.template.body or "").strip()
    labels = req.template.labels or []

    # Validate schedule and agent
    expr = _cron_of(req.schedule, c)
    agent_id = (await _agent_ok(p, req.template.agent_id)
                    or ((req.template.agent_id or "").strip() and "eri") or None)   # default agent kept

    # Build fields
    nxt = runner.Cron.parse(expr).next_after(time.time(), c["tz"]) if req.enabled else None

    template_dict = {
        "title": title,
        "body": body,
        "labels": labels,
        **({"goal_id": req.template.goal_id} if req.template.goal_id else {}),
        **({"assignee": req.template.assignee} if req.template.assignee else {}),
        **({"agent_id": agent_id} if agent_id else {}),
    }

    r = store.insert({
        "owner": p.user_id,
        "name": req.name.strip(),
        "prompt": title,  # required for schedules, reuse title
        "spec": req.schedule.model_dump(exclude_none=True),
        "cron": expr,
        "kind": "routine",
        "template": template_dict,
        "agent_id": agent_id,
        "notify": "failure",
        "enabled": req.enabled,
        "next_run": nxt,
        "space_id": space_id,
        "project_id": project_id,
        "run_as": who,
        "principal": {},
    })
    store.update(r["id"], {"principal": runner.principal_snapshot(p, r["id"])}, touch=False)
    runner.wake()
    return public_routine(store.get(r["id"]) or r)


@router.patch("/spaces/{space_id}/projects/{project_id}/routines/{routine_id}")
async def patch_routine(space_id: str, project_id: str, routine_id: str,
                       req: RoutinePatch,
                       p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    c = _guard(p)
    who = _in_space_hub(p, space_id)
    await _project_ok(space_id, project_id, who)
    can_edit = await _can_edit(p, space_id, project_id)
    if not can_edit:
        raise ApiError(403, "routine.forbidden", "you cannot edit routines in this project")

    r = store.get(routine_id)
    if r is None or r.get("kind") != "routine" or r.get("space_id") != space_id or r.get("project_id") != project_id:
        raise ApiError(404, "routine.not_found", "routine not found")

    f = {}
    if req.name is not None:
        f["name"] = req.name.strip()
    if req.schedule is not None:
        expr = _cron_of(req.schedule, c)
        f["spec"] = req.schedule.model_dump(exclude_none=True)
        f["cron"] = expr
    if req.template is not None:
        # Template is already validated by Pydantic
        title = req.template.title.strip()
        body = (req.template.body or "").strip()
        labels = req.template.labels or []
        agent_id = (await _agent_ok(p, req.template.agent_id)
                    or ((req.template.agent_id or "").strip() and "eri") or None)   # default agent kept
        f["template"] = {
            "title": title,
            "body": body,
            "labels": labels,
            **({"goal_id": req.template.goal_id} if req.template.goal_id else {}),
            **({"assignee": req.template.assignee} if req.template.assignee else {}),
            **({"agent_id": agent_id} if agent_id else {}),
        }
        f["prompt"] = title
        f["agent_id"] = agent_id
    if req.enabled is not None:
        f["enabled"] = req.enabled
        # Recompute next_run
        expr = f.get("cron", r["cron"])
        f["next_run"] = runner.Cron.parse(expr).next_after(time.time(), c["tz"]) if req.enabled else None

    store.update(routine_id, f)
    runner.wake()
    return public_routine(store.get(routine_id) or r)


@router.delete("/spaces/{space_id}/projects/{project_id}/routines/{routine_id}")
async def delete_routine(space_id: str, project_id: str, routine_id: str,
                        p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    c = _guard(p)
    who = _in_space_hub(p, space_id)
    await _project_ok(space_id, project_id, who)
    can_edit = await _can_edit(p, space_id, project_id)
    if not can_edit:
        raise ApiError(403, "routine.forbidden", "you cannot delete routines in this project")

    r = store.get(routine_id)
    if r is None or r.get("kind") != "routine" or r.get("space_id") != space_id or r.get("project_id") != project_id:
        raise ApiError(404, "routine.not_found", "routine not found")

    store.delete(routine_id)
    return {"status": "deleted", "id": routine_id}


@router.post("/spaces/{space_id}/projects/{project_id}/routines/{routine_id}/run", status_code=202)
async def run_routine_now(space_id: str, project_id: str, routine_id: str,
                         p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    c = _guard(p)
    who = _in_space_hub(p, space_id)
    await _project_ok(space_id, project_id, who)

    r = store.get(routine_id)
    if r is None or r.get("kind") != "routine" or r.get("space_id") != space_id or r.get("project_id") != project_id:
        raise ApiError(404, "routine.not_found", "routine not found")
    if not await _can_edit(p, space_id, project_id):
        raise ApiError(403, "routine.forbidden", "you cannot run routines in this project")

    rid, open_run = store.add_manual_run(r["id"], p.user_id)
    if rid is None:
        raise ApiError(409, "routine.running", "a run is already open")

    runner.wake()
    return {"run_id": rid}


@router.get("/spaces/{space_id}/projects/{project_id}/routines/{routine_id}/runs")
async def routine_runs(space_id: str, project_id: str, routine_id: str,
                      p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    c = _guard(p)
    who = _in_space_hub(p, space_id)
    await _project_ok(space_id, project_id, who)

    r = store.get(routine_id)
    if r is None or r.get("kind") != "routine" or r.get("space_id") != space_id or r.get("project_id") != project_id:
        raise ApiError(404, "routine.not_found", "routine not found")

    from .schedules.routes import public_run
    return {
        "runs": [public_run(run) for run in store.runs_for(routine_id, 100)]
    }
