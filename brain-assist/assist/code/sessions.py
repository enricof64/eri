# SPDX-License-Identifier: MPL-2.0
"""Creating a session and its first message, changing its model, recovering watchers after a restart."""
from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, Optional

from .. import approvals
from ..auth import Principal
from ..errors import ApiError
from .texts import t
from .access import assistant
from .session_store import CLOSED, _q, insert, row, update
from .session_view import context_policy, public, row_model_id
from .session_history import history_start
from .pr_state import _remember_approval
from .watcher import watch
from .pr_watch import _pr_watch_max_age, watch_pr
import assist.code.runner_client as runner_client

log = logging.getLogger("brain-assist.code")


async def set_model(p: Principal, r: Dict[str, Any], model: Optional[str], reasoning: Optional[str],
                    planner_model: Optional[str] = None, planner_reasoning: Optional[str] = None,
                    no_planner: bool = False) -> Dict[str, Any]:
    """SPEC §125: change the model (and reasoning) of a session between prompts.
    `model` None = the current base model; `reasoning` None = the current option
    when the model stays, else the person's default. The planner is kept unless
    one is named (`no_planner` drops it). Paid models: budget checked here, the
    client asked the confirmation (as at creation)."""
    from .. import model_registry, paid_models, chat_prefs
    from . import model_choice
    if r["status"] in CLOSED or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    reg = model_registry.load()
    person, scope = model_registry.caller(p)
    cur = model_choice.describe(r.get("model"), reg) or {}
    base = model or cur.get("model")
    try:
        ex, pl = model_registry.resolve_code(person, base, planner_model, scope=scope)
        if reasoning is None:
            reasoning = (cur.get("reasoning") if base == cur.get("model")
                         else model_choice.default_option(ex.id, chat_prefs.get(person), reg, person))
            _o = model_choice.options(ex.id, reg)
            reasoning = model_registry.clamp_option(reasoning, _o.get("reasoning_options") or [], _o.get("default_reasoning_option"))
        e_ex = model_choice.with_sampling(model_choice.entry(ex, reasoning, reg), ex, reasoning, person)
        entries = [e_ex]
        keep_planner = not no_planner and pl is None
        stored_pl = r.get("planner_model") if keep_planner else None
        if pl is not None:
            if planner_reasoning is None:
                planner_reasoning = model_choice.default_option(pl.id, chat_prefs.get(person), reg, person)
            e_pl = model_choice.with_sampling(model_choice.entry(pl, planner_reasoning, reg), pl, planner_reasoning, person)
            entries.append(e_pl)
            stored_pl = row_model_id(pl, e_pl)
    except model_registry.RegistryError as e:
        raise ApiError(422, "code.model", str(e))
    from . import key_access
    await key_access.ensure(entries)          # 422 code.model_key, not a bare 403 in the run
    for m in (ex, pl):
        if m is not None and m.paid:
            paid_models.ensure_budget(m.id, person)    # 402 code.budget_exceeded
    stored = row_model_id(ex, e_ex)
    info = model_choice.describe(stored, reg) or {}
    body = {"model": e_ex["id"], "models": entries, "keep_planner": keep_planner,
            "context_policy": context_policy(),
            "note": {"text": info.get("label") or stored, **({"mode": info["reasoning"]} if info.get("reasoning") else {})}}
    if pl is not None:
        body["planner_model"] = entries[1]["id"]
    elif not keep_planner:
        body["planner_model"] = None
    out = await runner_client.runner("POST", f"/sessions/{r['id']}/model", body)
    paid = bool(r.get("paid")) or ex.paid or bool(pl and pl.paid)
    update(r["id"], model=stored, planner_model=stored_pl, paid=1 if paid else 0)
    return {**public(row(r["id"]) or r), "changed": bool(out.get("changed"))}


async def _start_on_runner(r: Dict[str, Any], req: Dict[str, Any]) -> Dict[str, Any]:
    # SPEC §42.10: the owner's skills, read now (not kept in `start_request`)
    from .. import skills as _skills
    if r.get("space_id"):
        # SPEC §55: the person's skills of scope work/everywhere
        sk = _skills.for_code(r.get("author") or "", work=True) if r.get("author") else []
    else:
        sk = _skills.for_code(req.get("owner") or r.get("owner") or "")
    live = await runner_client.runner("POST", "/sessions", {**req, "id": r["id"], **({"skills": sk} if sk else {})},
                        timeout=120)
    update(r["id"], status=live.get("status") or "queued", branch=live.get("branch"))
    watch(r["id"])
    return live


async def create(p: Principal, mode: str, task: str, path: Optional[str], slug: Optional[str],
                 base: Optional[str], executor: Any, planner: Any, check: Optional[str],
                 title: str, code_mode: str = "classic", plan_tasks: bool = False, openspec_init: bool = False,
                 clone: Optional[Dict[str, Any]] = None, fetch: bool = False,
                 fetch_forge: Optional[Dict[str, Any]] = None,
                 project: Optional[Dict[str, Any]] = None,
                 visibility: Optional[str] = None,
                 reasoning: Optional[str] = None,
                 planner_reasoning: Optional[str] = None,
                 host_off: bool = False) -> Dict[str, Any]:
    import uuid
    from .. import approval_policy_settings, authz, safety_settings, spaces
    from . import memory
    from . import model_choice
    from .. import model_registry
    sid = uuid.uuid4().hex
    chosen = [executor] + ([planner] if planner else [])
    paid = any(m.paid for m in chosen)
    if paid:
        from .. import paid_models
        for m in chosen:
            if m.paid:
                paid_models.ensure_budget(m.id, model_registry.caller(p)[0])    # 402 code.budget_exceeded
    # SPEC §125: model + reasoning → the runner's entry (alias, or id@option with parameters)
    models = [model_choice.with_sampling(model_choice.entry(m, o), m, o, model_registry.caller(p)[0])
              for m, o in zip(chosen, (reasoning, planner_reasoning))]
    from . import key_access
    await key_access.ensure(models)           # 422 code.model_key, not a bare 403 in the run
    stored = [row_model_id(m, e) for m, e in zip(chosen, models)]
    graph_repo = (clone or {}).get("name") if mode == "clone" else (path or slug or "")
    work_space = spaces.space_id(p)
    work: Dict[str, Any] = {}
    if work_space:
        # SPEC §55: the project's journal and graph, never the person's
        graph_repo = (project or {}).get("graph_repo") or graph_repo
        work = {"slug": (project or {}).get("slug") or "", "space_id": work_space,
                "viewer": spaces.person(p)}
    task = (task or "").strip()
    # SPEC §28.5: without a task the context is computed for the first message
    ctx, ctx_info = (await memory.context_block(p.user_id, mode, path or graph_repo, task, sid, graph_repo,
                                                **work)
                     if task else ("", {}))
    # Compute session_mode for history metadata (informational only)
    # session_mode: "task" if code_mode=="plan" and plan_tasks else ("plan" if code_mode=="plan" else "classic")
    meta_session_mode = "task" if code_mode == "plan" and plan_tasks else ("plan" if code_mode == "plan" else "classic")

    req = {"owner": p.user_id, "mode": mode, "path": path, "slug": slug, "base": base, "task": task,
           "model": models[0]["id"], "planner_model": models[1]["id"] if planner else None,
           # no task: the runner takes the title from the first message
           "models": models, "check": check, "title": title if task else "",
           "meta": {"source": "brain-assist", "context_policy": context_policy(),
                    # SPEC §857: what this person lets Classic do without asking (the runner validates it again)
                    "classic_params": safety_settings.runner_params(str(spaces.person(p) or p.user_id)),
                    # the person's own approval policy (mode × category → allow|ask|deny); the runner clamps it again
                    "approval_policy": approval_policy_settings.runner_policy(
                        str(spaces.person(p) or p.user_id), await authz.is_admin(p))},
           "context": ctx, "context_info": ctx_info, "code_mode": code_mode, "plan_tasks": bool(plan_tasks),
           "openspec_init": bool(openspec_init), "clone": clone, "fetch": bool(fetch),
           "fetch_forge": fetch_forge, "graph_repo": graph_repo}
    if host_off:
        # SPEC §144: no host tools at the start (code-runner `meta.host_off`);
        # a host-access grant turns them on (§27.9)
        req["meta"] = {**req["meta"], "host_off": True}
    if work_space:
        # the runner keeps a work session off the host tools by default (on
        # request for an owner/admin who owns the server, §143) and on its own
        # repo's graph (code-runner `meta.space_id`, SPEC §55)
        req["meta"] = {**req["meta"], "space_id": work_space, "project_id": (project or {}).get("id"),
                       # SPEC §143: who drives it and their role (server tools on request)
                       "viewer": spaces.person(p), "space_manager": spaces.manager(p)}
        req["actor"] = spaces.person(p)
    shown = path or slug or ""
    cid = history_start(p, sid, title, task, {"mode": mode, "path": shown, "session_mode": meta_session_mode, "code_mode": code_mode},
                        project=project, visibility=visibility)
    if mode == "direct":
        insert(sid, p, mode, shown, title, stored[0], stored[1] if planner else None,
               "pending_approval", cid, start_request=req, paid=paid, session_mode=meta_session_mode, code_mode=code_mode,
               project=project, visibility=visibility)
        if not task:
            update(sid, first_context=json.dumps({"mode": mode, "path": path or graph_repo,
                                                  "graph_repo": graph_repo}))
        mins = max(1, round(approvals.ttl_s() / 60))
        res = await approvals.create_custom(
            p, {"channel": "code", "conversation_id": cid}, None, "code", "direct", shown,
            t("label_direct", path=shown), {"session_id": sid, "action": "direct"},
            t("approval_direct_title", assistant=assistant(p.user_id), path=shown),
            t("approval_direct_body", title=title) + f" ({mins} min)", "eri-code", hold_for=p)
        if res.get("status") not in ("created", "duplicate"):
            update(sid, status="error")
            raise ApiError(503, "code.approval_unavailable",
                           f"cannot ask for the approval ({res.get('status')})")
        _remember_approval(sid, "start", res["row"]["id"])
        return {**public(row(sid) or {}), "approval_id": res["row"]["id"]}
    insert(sid, p, mode, shown, title, stored[0], stored[1] if planner else None, "starting", cid,
           paid=paid, session_mode=meta_session_mode, code_mode=code_mode, project=project, visibility=visibility)
    if not task:
        update(sid, first_context=json.dumps({"mode": mode, "path": path or graph_repo,
                                              "graph_repo": graph_repo,
                                              **({"slug": work["slug"]} if work else {})}))
    try:
        live = await _start_on_runner(row(sid) or {}, req)
    except ApiError:
        update(sid, status="error")
        raise
    return public(row(sid) or {}, live)


async def first_message(r: Dict[str, Any], text: str) -> Dict[str, Any]:
    """SPEC §28.5: the extra body of the FIRST message of a session created
    without a task — the project context computed for that message (same
    block a session with a task gets at creation). {} for any other message."""
    from . import memory
    fc = json.loads(r.get("first_context") or "null")
    if not fc:
        return {}
    work = ({"slug": fc.get("slug") or r.get("project_slug") or "", "space_id": r["space_id"],
             "viewer": r.get("driver") or r.get("author") or ""} if r.get("space_id") else {})
    ctx, info = await memory.context_block(r["owner"], fc.get("mode") or r["mode"], fc.get("path") or None,
                                           text, r["id"], fc.get("graph_repo") or "", **work)
    return {"context": ctx, "context_info": info} if ctx else {}


def first_message_sent(r: Dict[str, Any], text: str) -> None:
    """The first message became the task: title of the session and of its
    conversation (unless the owner renamed it), no longer awaiting."""
    if not r.get("first_context"):
        return
    title = (text.strip().splitlines() or [""])[0][:80] or (r.get("title") or "")
    update(r["id"], first_context=None, title=title)
    cid = r.get("conversation_id")
    if not cid:
        return
    from ..history import service as history
    try:
        st = history.store()
        conv = st.get_conversation(cid)
        if conv is not None and conv.get("title_source") in ("none", "first_message"):
            st.update_conversation(cid, {"title": title, "title_source": "first_message"})
    except Exception:  # noqa: BLE001 - the history never blocks a session
        log.exception("code: title of %s not updated", cid)


def recover() -> int:
    """At startup: follow again the sessions that were active."""
    n = 0
    for r in _q("SELECT id FROM code_sessions WHERE status IN ('starting','queued','running',"
                "'waiting_approval')"):
        watch(r["id"])
        n += 1
    # Resume PR watches for finished sessions with PR
    for r in _q("SELECT id, created, pr_status FROM code_sessions WHERE status='finished' AND pr_status IS NOT NULL"):
        pr_data = json.loads(r["pr_status"] or "null")
        if pr_data and not pr_data.get("notified_sha") and "merge_ready" in pr_data:
            created = r.get("created") or 0
            if time.time() - float(created) < _pr_watch_max_age():
                watch_pr(r["id"])
    return n


def interactive_turns() -> int:
    """Chat/voice turns in flight right now (the GPU priority signal)."""
    from .. import orchestrator
    return sum(1 for s in list(orchestrator.SESSIONS.values()) if s.lock.locked())
