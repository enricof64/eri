# SPDX-License-Identifier: MPL-2.0
"""`/v1/schedules` — scheduled tasks of the token's user (SPEC §20).

Owner-scoped: every person sees and edits only their own schedules (a shared
account's schedules are not a thing: a task runs as one person).
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..crews import budget as crew_budget
from . import capability, checks, deliver_mail, delivery, runner, store
from .cron import Cron, CronError, min_gap, to_cron

router = APIRouter(prefix="/v1/schedules")

PRESETS = [
    {"kind": "daily", "fields": ["time"], "example": {"kind": "daily", "time": "08:00"}},
    {"kind": "weekly", "fields": ["days", "time"],
     "example": {"kind": "weekly", "days": ["mon"], "time": "08:00"}},
    {"kind": "hourly", "fields": ["every_hours", "minute"],
     "example": {"kind": "hourly", "every_hours": 4, "minute": 0}},
    {"kind": "cron", "fields": ["cron"], "example": {"kind": "cron", "cron": "0 8 * * 1-5"}},
]


class ScheduleSpec(BaseModel):
    kind: Literal["daily", "weekly", "hourly", "cron"]
    time: Optional[str] = Field(None, max_length=5)
    days: Optional[list] = Field(None, max_length=7)
    every_hours: Optional[int] = Field(None, ge=1, le=24)
    minute: Optional[int] = Field(None, ge=0, le=59)
    cron: Optional[str] = Field(None, max_length=120)


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=4000)
    schedule: ScheduleSpec
    agent_id: Optional[str] = Field(None, max_length=64)
    conversation_id: Optional[str] = Field(None, max_length=64)
    notify: Literal["always", "failure", "never"] = "always"
    max_runtime_s: Optional[float] = Field(None, ge=30)
    enabled: bool = True
    # SPEC §54.5, work spaces only: the brain project the task belongs to
    project_id: Optional[str] = Field(None, max_length=64)
    # SPEC §424 (ignored while AGENT_CHECKS_ENABLED is off)
    checks: Optional[list] = Field(None, max_length=checks.MAX_CHECKS)
    model_override: Optional[str] = Field(None, max_length=120)
    # SPEC §876 (ignored-with-an-error while AUTOMATIONS_DELIVERY_ENABLED is off): where the result goes. None = today's
    # behaviour (chat + the category preference of `job`); `mail` is parsed but refused until phase 6
    delivery: Optional[List[Literal["push", "chat", "whatsapp", "mail"]]] = Field(None, max_length=4)
    # SPEC §880: what an unattended run may do (`act` is not a class); 422 while SCHEDULES_INBOX is off
    capability: Optional[Literal["read", "inbox", "propose"]] = None
    # SPEC §899: the recipients of `mail` delivery, typed by the person, and the confirmation token `POST /mail-check`
    # returned for exactly that list. Never read from a model, a prompt or a document.
    mail_to: Optional[List[str]] = Field(None, max_length=deliver_mail.MAX_RECIPIENTS)
    mail_confirm: Optional[str] = Field(None, max_length=64)
    # Phase 7: cost of a crew run, `{max_steps, token_cap}`; crews only (422 `schedule.budget` otherwise)
    budget: Optional[dict] = None


class SchedulePatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    prompt: Optional[str] = Field(None, min_length=1, max_length=4000)
    schedule: Optional[ScheduleSpec] = None
    agent_id: Optional[str] = Field(None, max_length=64)
    conversation_id: Optional[str] = Field(None, max_length=64)
    notify: Optional[Literal["always", "failure", "never"]] = None
    max_runtime_s: Optional[float] = Field(None, ge=30)
    enabled: Optional[bool] = None
    checks: Optional[list] = Field(None, max_length=checks.MAX_CHECKS)
    model_override: Optional[str] = Field(None, max_length=120)
    delivery: Optional[List[Literal["push", "chat", "whatsapp", "mail"]]] = Field(None, max_length=4)
    capability: Optional[Literal["read", "inbox", "propose"]] = None
    mail_to: Optional[List[str]] = Field(None, max_length=deliver_mail.MAX_RECIPIENTS)
    mail_confirm: Optional[str] = Field(None, max_length=64)
    budget: Optional[dict] = None


class MailCheckIn(BaseModel):
    addresses: List[str] = Field(..., max_length=deliver_mail.MAX_RECIPIENTS)


class PreviewIn(BaseModel):
    schedule: ScheduleSpec
    count: int = Field(5, ge=1, le=20)


def _guard(p: Principal) -> Dict[str, Any]:
    c = runner.cfg()
    if not c["enabled"]:
        raise ApiError(503, "schedule.disabled", "scheduled tasks are disabled on this server")
    if p.unrestricted:
        raise ApiError(403, "schedule.forbidden", "an 'all' token is not a person: use a personal token")
    return c


def _cron_of(spec: ScheduleSpec, c: Dict[str, Any]) -> str:
    try:
        expr = to_cron(spec.model_dump(exclude_none=True))
        cr = Cron.parse(expr)
    except CronError as e:
        raise ApiError(422, "schedule.invalid", str(e))
    now = time.time()
    if cr.next_after(now, c["tz"]) is None:
        raise ApiError(422, "schedule.never", "this schedule never runs")
    gap = min_gap(cr, c["tz"], now)
    if gap is not None and gap < c["min_interval"]:
        raise ApiError(422, "schedule.too_frequent",
                       f"runs at most every {int(c['min_interval'] // 60)} minutes")
    return expr


def _delivery_ok(p: Principal, items: Optional[List[str]]) -> Optional[List[str]]:
    """SPEC §876: the delivery list as it will be stored (canonical order), or an error. None = the default."""
    if items is None:
        return None
    if not delivery.enabled():
        raise ApiError(422, "schedule.delivery_off", "choosing where a result goes is not enabled on this server")
    code, msg = delivery.check(delivery.normalize(items), work_space=getattr(p, "space", None) is not None,
                               mail_available=deliver_mail.available())
    if code:
        raise ApiError(422, code, msg or code)
    return delivery.normalize(items)


async def _agent_ok(p: Principal, agent_id: Optional[str]) -> Optional[str]:
    if runner.is_default_agent(agent_id):
        return None
    agent_id = agent_id.strip()
    if not runner.AGENT_ID_RX.match(agent_id):
        raise ApiError(422, "schedule.agent_invalid", "invalid agent id")
    # With an agents module present the id must exist now; without one it is
    # stored as given and the run reports «agent not available».
    if runner.resolver_available():
        await runner.resolve_agent(p, agent_id)
    return agent_id


def _model_ok(p: Principal, model: Optional[str]) -> Optional[str]:
    m = (model or "").strip()
    if not m:
        return None
    from ..agents import service as agents
    if not agents.model_ok(m, p):
        raise ApiError(422, "schedule.model_invalid", f"model '{m}' is not available to you")
    return m


def _capability_ok(p: Principal, cls: Optional[str], agent_id: Optional[str]) -> Optional[str]:
    """SPEC §880: the class a job may carry. Off by default; the inbox tools are for a person's own personal tasks
    (not a work space's) and a crew has its own members' rules, so neither takes a class."""
    if cls is None:
        return None
    if not capability.enabled():
        raise ApiError(422, "schedule.capability_disabled", "capability classes are not enabled on this server")
    if (agent_id or "").startswith("crew:"):
        raise ApiError(422, "schedule.capability_crew", "a crew has no capability class")
    if cls == "inbox" and getattr(p, "space", None) is not None:
        raise ApiError(422, "schedule.capability_personal_only", "the inbox class is for personal tasks only")
    return cls


async def _conversation_ok(p: Principal, cid: Optional[str]) -> Optional[str]:
    if not cid:
        return None
    from ..history import service as history
    conv, acc = await history.readable(cid, p)
    if conv["owner"] != p.user_id or conv.get("read_only") or not history.can_manage(conv, acc):
        raise ApiError(409, "schedule.conversation", "results can only go to one of your own chats")
    return cid


async def _project_ok(p: Principal, project_id: Optional[str]) -> Optional[str]:
    """SPEC §54.5: a work task may name a project of the space (its results
    go to that project's chat folder); a project-scoped member must."""
    sp = getattr(p, "space", None)
    pid = (project_id or "").strip() or None
    if sp is None:
        if pid:
            raise ApiError(422, "schedule.project_work_only", "projects apply to work-space tasks")
        return None
    if sp.selected and (not pid or pid not in (sp.project_ids or ())):
        raise ApiError(403, "space.project_required", "pick one of your projects")
    if pid:
        from .. import brain, spaces
        try:
            known = {x.get("id") for x in await brain.space_projects(sp.id, spaces.person(p))}
        except ApiError:
            known = set()
        if pid not in known:
            raise ApiError(404, "schedule.project_not_found", "project not found in this space")
    return pid


def _in_space(s: Dict[str, Any], p: Principal) -> bool:
    """`p` sees this schedule: its own (personal), or one of its space's
    (a project-scoped member: of their projects)."""
    from .. import spaces
    sp = getattr(p, "space", None)
    if s["owner"] != p.user_id:
        return False
    if sp is None:
        return not s.get("space_id")
    if s.get("space_id") not in (None, sp.id):
        return False
    return not sp.selected or s.get("project_id") in (sp.project_ids or ()) \
        or s.get("run_as") == spaces.person(p)


def _mail_fields(p: Principal, dlv: Optional[List[str]], req: Any, sent: set, cur: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """SPEC §899: the `mail_to` / `mail_off` columns for a create (`cur` None) or a patch, after the checks.

    A list is saved only with the confirmation token of exactly that list and that person; `mail` in the delivery needs a
    list; a list without `mail` in the delivery is refused; leaving `mail` out clears the list. Editing the list resets the
    recipients a rejection had switched off."""
    from .. import spaces
    who = str(spaces.person(p) or p.user_id)
    has_mail = "mail" in (dlv or [])
    stored = (cur or {}).get("mail_to") or []
    if "mail_to" in sent and req.mail_to is not None:
        addrs, err = deliver_mail.normalize(req.mail_to)
        if err:
            raise ApiError(422, "schedule.mail_to", err)
        if not has_mail:
            raise ApiError(422, "schedule.mail_to", "recipients need `mail` in delivery")
        if not addrs or not deliver_mail.verify(who, addrs, req.mail_confirm):
            raise ApiError(422, "schedule.mail_confirm", "confirm the recipients first (POST /v1/schedules/mail-check)")
        return {"mail_to": addrs, "mail_off": None}
    if has_mail and not stored:
        raise ApiError(422, "schedule.mail_to", "delivery by mail needs the recipients")
    if cur is not None and "delivery" in sent and not has_mail and (stored or cur.get("mail_off")):
        return {"mail_to": None, "mail_off": None}
    return {}


def _iso(ts: Optional[float], tz: str) -> Optional[str]:
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).isoformat() if ts else None


def public(s: Dict[str, Any]) -> Dict[str, Any]:
    tz = runner.cfg()["tz"]
    out = _public(s, tz)
    if s.get("budget"):
        out["budget"] = s["budget"]
    if checks.enabled():              # SPEC §424: additive, only while the flag is on
        out.update(checks=s.get("checks") or [], model_override=s.get("model_override"),
                   last_checked_at=s.get("last_checked_at"), quiet_streak=int(s.get("quiet_streak") or 0),
                   failures=int(s.get("failures") or 0), backoff_until=s.get("backoff_until"))
    if delivery.enabled():            # SPEC §876: additive, only while the flag is on
        out.update(delivery=delivery.stored(s), delivery_effective=delivery.effective(s))
        if "mail" in (delivery.stored(s) or []):      # SPEC §899: shown back with the job (the person's own list)
            out.update(mail_to=s.get("mail_to") or [], mail_off=s.get("mail_off") or [])
    if capability.enabled():           # SPEC §880: additive, only while the switch is on
        out.update(capability=capability.valid(s.get("capability")),
                   capability_label=capability.plain_words(capability.valid(s.get("capability"))))
    if s.get("space_id"):              # SPEC §54.5 (personal rows: shape unchanged)
        out.update(space_id=s["space_id"], project_id=s.get("project_id"), run_as=s.get("run_as"),
                   trigger=s.get("trigger") or "cron")
    return out


def _public(s: Dict[str, Any], tz: str) -> Dict[str, Any]:
    return {"id": s["id"], "name": s["name"], "prompt": s["prompt"], "schedule": s["spec"],
            "cron": s["cron"], "timezone": tz, "agent_id": s.get("agent_id") or "eri",
            "conversation_id": s.get("conversation_id"),
            "deep_link": f"brain://chat/{s['conversation_id']}" if s.get("conversation_id") else None,
            "notify": s["notify"], "max_runtime_s": s["max_runtime_s"], "enabled": s["enabled"],
            "next_run": s.get("next_run"), "next_run_local": _iso(s.get("next_run"), tz),
            "last_run_at": s.get("last_run_at"), "last_status": s.get("last_status"),
            "last_error": s.get("last_error"), "running": store.open_runs(s["id"]) > 0,
            "created_at": s["created_at"], "updated_at": s["updated_at"]}


def public_run(r: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: r.get(k) for k in ("id", "schedule_id", "trigger", "status", "scheduled_for", "created",
                                 "started", "finished", "conversation_id", "message_id", "result",
                                 "error", "notified", "steps", "tools", "model")} | {
        "deep_link": f"brain://chat/{r['conversation_id']}" if r.get("conversation_id") else None}
    if delivery.enabled():            # SPEC §876: the outcome per sink, e.g. {"chat": "ok", "push": "ok"}
        out["delivery"] = r.get("delivery")
    if r.get("actions"):               # SPEC §880: what an `inbox` run did
        import json
        try:
            out["actions"] = json.loads(r["actions"])
        except ValueError:
            pass
    return out


def _seen(sid: str, p: Principal) -> Dict[str, Any]:
    s = store.get(sid)
    if s is None or not _in_space(s, p):
        raise ApiError(404, "schedule.not_found", "scheduled task not found")
    return s


def _own(sid: str, p: Principal) -> Dict[str, Any]:
    """A task `p` may change: its own; in a work space the member's own, or
    any of the space for an owner/admin (design §3.1)."""
    from .. import spaces
    s = _seen(sid, p)
    if s.get("space_id") and not spaces.manager(p) and s.get("run_as") != spaces.person(p):
        raise ApiError(403, "schedule.forbidden", "only its creator or a space admin can change it")
    return s


def _budget_ok(agent_id: Optional[str], raw: Any) -> Optional[Dict[str, int]]:
    """Phase 7: a budget is validated and kept for a crew target only (null clears it)."""
    b = crew_budget.clean(raw)
    if b and not str(agent_id or "").startswith("crew:"):
        raise ApiError(422, "schedule.budget", "a budget applies to a crew target only")
    return b


def _runtime(v: Optional[float], c: Dict[str, Any]) -> float:
    return float(min(v or c["default_runtime"], c["max_runtime"]))


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("")
async def list_schedules(p: Principal = Depends(require_principal)):
    c = _guard(p)
    sp = getattr(p, "space", None)
    rows = (store.list_for(p.user_id) if sp is None else
            [s for s in store.list_for(p.user_id, sp.id) if _in_space(s, p)])
    return {"schedules": [public(s) for s in rows], "timezone": c["tz"],
            "presets": PRESETS,
            "limits": {"max_per_user": c["max_per_user"], "min_interval_s": c["min_interval"],
                       "max_runtime_s": c["max_runtime"], "default_runtime_s": c["default_runtime"]},
            "agents_available": runner.resolver_available()}


@router.get("/checks")
async def checks_catalogue(p: Principal = Depends(require_principal)):
    _guard(p)
    if not checks.enabled():
        raise ApiError(404, "schedule.checks_off", "checks before the model are not enabled on this server")
    return {"checks": checks.catalogue()}


@router.post("/preview")
async def preview(req: PreviewIn, p: Principal = Depends(require_principal)):
    c = _guard(p)
    expr = _cron_of(req.schedule, c)
    runs = Cron.parse(expr).upcoming(time.time(), c["tz"], req.count)
    return {"cron": expr, "timezone": c["tz"], "next_runs": runs,
            "next_runs_local": [_iso(x, c["tz"]) for x in runs]}


@router.post("/mail-check")
async def mail_check(req: MailCheckIn, p: Principal = Depends(require_principal)):
    """SPEC §899: the step that shows the typed recipients back. Returns the normalised list, the addresses that are not one
    of the person's own (`external`: the form shows the warning) and the `confirm` token the save must carry."""
    _guard(p)
    from .. import spaces
    if not deliver_mail.available():
        raise ApiError(422, "schedule.delivery_mail", "mail delivery is not available on this server")
    if getattr(p, "space", None) is not None:
        raise ApiError(422, "schedule.delivery_work", "a work-space task never goes to a personal channel such as mail")
    out = await deliver_mail.check(str(spaces.person(p) or p.user_id), req.addresses)
    if out.get("error"):
        raise ApiError(422, "schedule.mail_to", out["error"])
    return out


@router.post("", status_code=201)
async def create(req: ScheduleIn, p: Principal = Depends(require_principal)):
    c = _guard(p)
    from .. import spaces
    sp = getattr(p, "space", None)
    n = store.count(p.user_id, spaces.person(p)) if sp is not None else store.count(p.user_id)
    if n >= c["max_per_user"]:
        raise ApiError(409, "schedule.too_many", "too many scheduled tasks")
    expr = _cron_of(req.schedule, c)
    agent_id = await _agent_ok(p, req.agent_id)
    cap = _capability_ok(p, req.capability, agent_id)
    cid = await _conversation_ok(p, req.conversation_id)
    pid = await _project_ok(p, req.project_id)
    dlv = _delivery_ok(p, req.delivery)
    mail = _mail_fields(p, dlv, req, req.model_fields_set, None)
    nxt = Cron.parse(expr).next_after(time.time(), c["tz"]) if req.enabled else None
    work = ({"space_id": sp.id, "project_id": pid, "run_as": spaces.person(p), "trigger": "cron"}
            if sp is not None else {})
    s = store.insert({"owner": p.user_id, "name": req.name.strip(), "prompt": req.prompt.strip(),
                      "spec": req.schedule.model_dump(exclude_none=True), "cron": expr,
                      "agent_id": agent_id, "conversation_id": cid, "notify": req.notify,
                      "max_runtime_s": _runtime(req.max_runtime_s, c), "enabled": req.enabled,
                      "next_run": nxt, "principal": {}, **work, **({"capability": cap} if cap else {}),
                      **({"checks": checks.validate(req.checks), "model_override": _model_ok(p, req.model_override)}
                         if checks.enabled() else {}),
                      **({"delivery": dlv} if dlv is not None else {}), **mail,
                      **({"budget": b} if (b := _budget_ok(agent_id, req.budget)) else {})})
    store.update(s["id"], {"principal": runner.principal_snapshot(p, s["id"])}, touch=False)
    runner.wake()
    return public(store.get(s["id"]) or s)


@router.get("/system")
async def system_jobs(p: Principal = Depends(require_principal)):
    """SPEC §876: the host-cron and worker jobs of the caller (a view of `GET /v1/automations`); declared before
    `/{sid}` so that «system» is never read as a schedule id."""
    from . import automations
    return await automations.build(p, only_system=True)


@router.get("/{sid}")
async def get_schedule(sid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    return public(_seen(sid, p))


@router.patch("/{sid}")
async def patch(sid: str, req: SchedulePatch, p: Principal = Depends(require_principal)):
    c = _guard(p)
    s = _own(sid, p)
    f: Dict[str, Any] = {}
    sent = req.model_fields_set
    if req.name is not None:
        f["name"] = req.name.strip()
    if req.prompt is not None:
        f["prompt"] = req.prompt.strip()
    if req.notify is not None:
        f["notify"] = req.notify
    if req.max_runtime_s is not None:
        f["max_runtime_s"] = _runtime(req.max_runtime_s, c)
    if "agent_id" in sent:
        f["agent_id"] = await _agent_ok(p, req.agent_id)
    if "conversation_id" in sent:
        f["conversation_id"] = await _conversation_ok(p, req.conversation_id)
    if "capability" in sent:                 # SPEC §880 (null clears it)
        f["capability"] = _capability_ok(p, req.capability, f["agent_id"] if "agent_id" in f else s.get("agent_id"))
    elif s.get("capability") and (f.get("agent_id") or "").startswith("crew:"):
        raise ApiError(422, "schedule.capability_crew", "a crew has no capability class")
    if checks.enabled():
        if "checks" in sent:
            f["checks"] = checks.validate(req.checks)
            if f["checks"] is None:
                f["quiet_streak"] = 0
        if "model_override" in sent:
            f["model_override"] = _model_ok(p, req.model_override)
    if "budget" in sent:                     # phase 7 (null clears it)
        f["budget"] = _budget_ok(f["agent_id"] if "agent_id" in f else s.get("agent_id"), req.budget)
    if "delivery" in sent:
        f["delivery"] = _delivery_ok(p, req.delivery)      # null = back to the default
    if "delivery" in sent or "mail_to" in sent:            # SPEC §899
        eff = f["delivery"] if "delivery" in f else delivery.stored(s)
        f.update(_mail_fields(p, eff, req, sent, s))
    expr = s["cron"]
    if req.schedule is not None:
        expr = _cron_of(req.schedule, c)
        f["spec"], f["cron"] = req.schedule.model_dump(exclude_none=True), expr
    enabled = s["enabled"] if req.enabled is None else req.enabled
    f["enabled"] = enabled
    if req.schedule is not None or req.enabled is not None:
        # The next slot is recomputed from NOW: re-enabling never fires the
        # slots that passed while the task was off.
        f["next_run"] = Cron.parse(expr).next_after(time.time(), c["tz"]) if enabled else None
    # The task keeps running as its creator (the snapshot is refreshed with
    # the scope of the token that edits it, which is the same person). In a
    # work space an admin editing someone's task leaves its member as is.
    from .. import spaces
    if not s.get("space_id") or s.get("run_as") == spaces.person(p):
        f["principal"] = runner.principal_snapshot(p, sid)
    store.update(sid, f)
    runner.wake()
    return public(store.get(sid) or s)


@router.delete("/{sid}")
async def delete(sid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    _own(sid, p)
    return {"deleted": store.delete(sid)}


@router.post("/{sid}/run", status_code=202)
async def run_now(sid: str, p: Principal = Depends(require_principal)):
    _guard(p)
    s = _own(sid, p)
    rid, open_run = store.add_manual_run(s["id"], p.user_id)
    if rid is None:
        raise ApiError(409, "schedule.running", f"a run is already {open_run.get('status') if open_run else 'open'}")
    runner.wake()
    return {"run": public_run(store.get_run(rid) or {}), "schedule": public(store.get(sid) or s)}


@router.get("/{sid}/runs")
async def runs(sid: str, limit: int = Query(20, ge=1, le=100), p: Principal = Depends(require_principal)):
    _guard(p)
    _seen(sid, p)
    return {"runs": [public_run(r) for r in store.runs_for(sid, limit)]}
