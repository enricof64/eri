# SPDX-License-Identifier: MPL-2.0
"""`/v1/code/*` — ERI Code sessions (SPEC §25). Owner only (CODE_OWNERS) in the
personal space; in a work space by space role, on the projects' primary repos
(SPEC §55, `work.py`).

    GET    /v1/code/projects                     picker (folders of the projects root)
    GET    /v1/code/models                       models usable by Code for this user
    GET    /v1/models/registry?use=chat|code     the shared model registry (§25.4)
    POST   /v1/code/sessions                     {mode, path|slug, task? (empty = ready, waits for the first message), model?, planner_model?,
                                                  reasoning?, planner_reasoning? (SPEC §125), base?, check?,
                                                  code_mode?: classic|plan|semi_auto|full_auto, plan_tasks?, openspec_init?,
                                                  auto_confirmed? (required for semi_auto/full_auto); (or legacy session_mode/permission_mode; ticket #42),
                                                  artifact_id? (SPEC §147: an artifact the session may read)}
    GET    /v1/code/sessions                     list
    GET    /v1/code/sessions/{id}                state (+ runner state)
    GET    /v1/code/sessions/{id}/events         SSE (`?after=<seq>`, `?view=1` for screen view), `?wait=0` JSON snapshot
    POST   /v1/code/sessions/{id}/message        {text, delivery: prompt|steer|follow_up}
    POST   /v1/code/sessions/{id}/model          {model?, reasoning?, planner_model?, planner_reasoning?, no_planner?}
                                                  the model of the next prompts (SPEC §125; 409 while working)
    POST   /v1/code/sessions/{id}/resume         continue after an interruption
    GET    /v1/code/sessions/{id}/shared         files the agent shared with share_file (SPEC §137)
    GET    /v1/code/sessions/{id}/shared/{file_id}  one shared file, streamed (Content-Disposition: attachment)
    GET    /v1/code/sessions/{id}/files?path=    the workspace, read-only (SPEC §147, `browse.py`; also /file)
    POST   /v1/code/sessions/{id}/abort
    POST   /v1/code/sessions/{id}/compact        condense the agent's context now (idle sessions; 409 otherwise)
    GET    /v1/code/sessions/{id}/diff
    POST   /v1/code/sessions/{id}/check          run the session's check command (422 code.check_none)
    POST   /v1/code/sessions/{id}/approvals/{request_id}  {decision, nonce, remember?} (same rules as §15)
    POST   /v1/code/sessions/{id}/host-access    {enable, reason?} server access for this session; revoke needs no approval
    POST   /v1/code/sessions/{id}/direct-exec    {command} `!<command>` (SPEC §27.10): host_exec's own path, minus the
                                                  phone-approval wait — the account owner's personal space ONLY,
                                                  never a work space, never anyone else's token (`require_owner`)
    POST   /v1/code/sessions/{id}/net-access     {enable: false} «Revoca internet» (SPEC §138.2; on = the approval card)
    GET    /v1/code/sessions/{id}/pr             fetch and cache PR status
    POST   /v1/code/sessions/{id}/merge          {method?: squash|merge|rebase} request merge approval
    POST   /v1/code/sessions/{id}/extend         extend session budget
    POST   /v1/code/sessions/{id}/finish         {action: keep|discard|pr|publish, connection_id?, remote?,
                                                  repo_name?, repo_owner?, private?}; pr/publish = phone approval
    (connections / capabilities: see forges.py)
    DELETE /v1/code/sessions/{id}
    PATCH  /v1/code/sessions/{id}                {visibility: project|private} (work space; author or admin)
    GET    /v1/code/sessions/{id}/plan           the OpenSpec plan (state, tasks, proposal/design/tasks/specs) §25.16
    POST   /v1/code/sessions/{id}/plan/review    {action: approve|revise|reject, feedback?}
    POST   /v1/code/sessions/{id}/mode           {code_mode: classic|plan|semi_auto|full_auto, plan_tasks?, openspec_init?,
                                                  confirmed?} (or legacy {session_mode, permission_mode}; ticket #42)
    GET    /v1/code/maintenance                  disk space, stale worktrees, cleanup state (P3)
    POST   /v1/code/maintenance/gc               {delete_branches?: [ids]} clean now (unpushed = phone approval)
    GET    /v1/code/internal/priority            {interactive: n} for the egress proxy (own token)
"""
from __future__ import annotations

import hmac
import json
import logging
import re
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .. import approvals, attachments, lifecycle, model_registry, model_sampling
from ..auth import Principal, require_principal
from ..config import settings
from ..errors import ApiError
from . import cli_sync, forges, graph, work
from . import service as svc

log = logging.getLogger("brain-assist.code.routes")

router = APIRouter()


@router.get("/v1/models/registry")
async def registry(use: Literal["chat", "code"] = "chat", p: Principal = Depends(require_principal)):
    try:
        # the PERSON's models; BYOK ones of the scope (the person in
        # Personal, the work space's own keys in a work space, SPEC §73)
        person, scope = model_registry.caller(p)
        rows = model_registry.visible(person, use, scope=scope)
    except model_registry.RegistryError as e:
        raise ApiError(500, "models.registry_invalid", str(e))
    reg = model_registry.load()
    if use == "code":
        # SPEC §125: names, reasoning caps and the person's start option per row
        from .model_choice import code_rows
        from . import key_access
        rows = code_rows(rows, person, reg)
        # 19/12: what the runner's LiteLLM key does not allow is marked, never offered as if it worked
        rows = key_access.annotate(rows, await key_access.allowed(), reg)
    result = {"use": use, "results": rows, "defaults": reg.defaults}
    # §73.2: a work space lists only its own keys' models (never a member's personal key): the apps say so in the picker
    # (§73.9: not when the administrator extended the person's keys to every project)
    result["space_scoped"] = getattr(p, "space", None) is not None and model_registry.space_note_applies(person, reg)
    if use == "chat":
        result["auto"] = {**model_registry.caps(model_registry.auto_thinking(reg)),
                          **model_sampling.wire(settings().model_default, reg)}      # SPEC §842: the Style slider
        result["default_model"] = model_registry.default_row(reg)    # §25.4.1
        # the attachment limits of a turn, so the clients check before they copy or send (SPEC §839.5)
        result["attachments"] = {"max_files": attachments.max_count(), "max_bytes": attachments.max_bytes()}
    return result


@router.get("/v1/code/models")
async def code_models(p: Principal = Depends(require_principal)):
    svc.require_code(p)
    return await registry("code", p)


@router.get("/v1/code/projects")
async def projects(details: bool = False, include_worktrees: bool = False,
                   p: Principal = Depends(require_principal)):
    svc.require_code(p)
    if getattr(p, "space", None) is not None:
        # SPEC §55: only the folders holding a project's codebase
        rows, _ = await _work_rows(p, include_worktrees)
        if not details:
            rows = [{k: v for k, v in r.items() if k not in ("remotes", "push_targets")} for r in rows]
        return {"results": rows, "space_id": p.space.id}
    out = await svc.runner("GET", "/projects", params={"details": str(details).lower(),
                                                       "include_worktrees": str(include_worktrees).lower()})
    if details:
        conns = forges.rows(p.user_id)
        for row in (out or {}).get("results") or []:
            row["push_targets"] = forges.targets(p.user_id, row.get("remotes") or [], conns)
    return out


@router.get("/v1/code/catalog")
async def catalog(p: Principal = Depends(require_principal)):
    """Unified local/forge/graph project picker (§28.1).

    Local folders remain authoritative for worktree sessions.  A graph badge
    is added from the read-only graph index; connected forges are advertised
    without leaking their credentials, so clients can offer clone mode.
    """
    svc.require_code(p)
    if getattr(p, "space", None) is not None:
        return await _work_catalog(p)
    local = await svc.runner("GET", "/projects", params={"details": "true", "include_worktrees": "false"})
    indexed, graph_state = await graph.indexed()
    conns = forges.rows(p.user_id)
    rows = []
    for project in (local or {}).get("results") or []:
        remotes = project.get("remotes") or []
        names = [project.get("path") or project.get("name") or ""]
        for rem in remotes:
            parsed = forges.parse_remote(str(rem.get("url") or ""))
            if parsed:
                names.append(parsed[2])
        gid = next((graph.slug(n) for n in names if graph.slug(n) in indexed), graph.slug(names[0]))
        rows.append({**project, "identity": gid, "badges": {"local": True, "graph": gid in indexed,
                     "github": any(t["provider"] == "github" for t in forges.targets(p.user_id, remotes, conns)),
                     "forgejo": any(t["provider"] == "forgejo" for t in forges.targets(p.user_id, remotes, conns))},
                     "graph": indexed.get(gid), "push_targets": forges.targets(p.user_id, remotes, conns)})
    return {"projects": rows, "graph": graph_state,
            "connections": [{**forges.public(c), "clone": True} for c in conns]}


async def _work_rows(p: Principal, include_worktrees: bool = False):
    """(local folders of the space's code projects, the projects) — SPEC §55.
    A folder appears only when it holds a project's codebase (`work.matches`);
    its push targets are the primary's, through the space's connections."""
    projects_ = await work.projects(p)
    local = await svc.runner("GET", "/projects", params={"details": "true",
                                                         "include_worktrees": str(include_worktrees).lower()})
    rows = []
    for row in (local or {}).get("results") or []:
        pr = work.project_for_row(row, projects_)
        if pr is None:
            continue
        rows.append({**row, "project_id": pr["id"], "project": work.public(pr),
                     "push_targets": work.targets(p.space.id, row.get("remotes") or [], pr)})
    return rows, projects_


async def _work_catalog(p: Principal) -> Dict[str, Any]:
    """The catalog of a work space (SPEC §55): the projects where the person
    may use ERI Code, each with its primary repo, the local folders that hold
    it, and the space's connections (clone mode on the primary)."""
    rows, projects_ = await _work_rows(p)
    indexed, graph_state = await graph.indexed()
    out = []
    for row in rows:
        pr = next(x for x in projects_ if x["id"] == row["project_id"])
        gid = graph.slug(pr["graph_repo"] or (pr["primary"] or {}).get("repo") or row.get("path") or "")
        ts = row["push_targets"]
        out.append({**row, "identity": gid, "graph": indexed.get(gid),
                    "badges": {"local": True, "graph": gid in indexed,
                               "github": any(t_["provider"] == "github" for t_ in ts),
                               "forgejo": any(t_["provider"] == "forgejo" for t_ in ts)}})
    local_ids = {r["project_id"] for r in rows}
    conns = forges.space_rows(p.space.id)
    return {"projects": out, "graph": graph_state, "space_id": p.space.id,
            "space_projects": [{**work.public(pr), "local": pr["id"] in local_ids,
                                "clone": bool(pr["primary"]) and any(
                                    c["provider"] == pr["primary"]["provider"] for c in conns)}
                               for pr in projects_],
            "connections": [{**forges.public(c), "clone": True} for c in conns]}


class CreateIn(BaseModel):
    mode: Literal["worktree", "new", "direct", "clone"] = "worktree"
    path: Optional[str] = Field(None, max_length=300)
    slug: Optional[str] = Field(None, max_length=63)
    base: Optional[str] = Field(None, max_length=100)
    # empty = start in an empty, ready session (SPEC §28.5): workspace prepared
    # now (worktree / clone / folder), the first message is sent later
    task: str = Field("", max_length=20000)
    model: Optional[str] = Field(None, max_length=120)
    planner_model: Optional[str] = Field(None, max_length=120)
    # SPEC §125: one of the model's `reasoning_options` (off | a level | on);
    # absent = the person's chat default for a base model, the alias's own for an alias
    reasoning: Optional[str] = Field(None, max_length=16)
    planner_reasoning: Optional[str] = Field(None, max_length=16)
    check: Optional[str] = Field(None, max_length=500)
    title: Optional[str] = Field(None, max_length=200)
    # Code modes (SPEC ticket #42): the new unified mode system
    code_mode: Optional[Literal["classic", "plan", "semi_auto", "full_auto"]] = None
    plan_tasks: bool = False
    # Legacy: session_mode and permission_mode (mapped to code_mode); kept for backwards compatibility
    # session modes (SPEC §25.16). `openspec_init` = consent to create openspec/
    # in a project without it (plan/task); `auto_confirmed` = the client showed
    # the «use with care» confirmation (required for auto)
    session_mode: Optional[Literal["classic", "plan", "task", "auto"]] = None
    openspec_init: bool = False
    auto_confirmed: bool = False
    # permission mode (SPEC §25.17); None = Ask (or Auto with session_mode auto)
    permission_mode: Optional[Literal["ask", "auto", "plan", "bypass"]] = None
    connection_id: Optional[str] = Field(None, max_length=64)
    repo_owner: Optional[str] = Field(None, max_length=100)
    repo_name: Optional[str] = Field(None, max_length=100)
    fetch: bool = False
    # SPEC §55, work spaces only: the brain project (else found from the
    # folder / repo) and who sees the session (default: the project)
    project_id: Optional[str] = Field(None, max_length=64)
    visibility: Optional[Literal["project", "private"]] = None
    # SPEC §144: start WITHOUT the host tools (only ever removes them): the
    # session gets them through its own approval flow (host access, §27.9)
    host_off: bool = False
    # SPEC §147: «Manda a ERI Code» on an artifact — the session may read it with
    # read_artifact (the person must see it from the project's space)
    artifact_id: Optional[str] = Field(None, max_length=40, pattern=r"^art_[0-9a-f]{1,32}$")


async def _work_project(p: Principal, req: CreateIn) -> Dict[str, Any]:
    """The project a work session opens (SPEC §55): named by `project_id` or
    found from the folder / the cloned repo, and only on its codebase — a
    folder holding the primary (or a `code_path` of the project), or a clone
    of the primary through one of the space's connections."""
    # direct (the folder itself, phone approval + snapshot): the space's owners/admins only
    direct_ok = req.mode == "direct" and bool(getattr(p.space, "manager", False))
    if req.mode not in ("worktree", "clone") and not direct_ok:
        raise ApiError(422, "code.mode_work",
                       "in a work space ERI Code works on a project's repository (worktree or clone; "
                       "direct: owners/admins only)")
    if req.project_id is None and req.mode == "clone":
        raise ApiError(422, "code.project_required", "name the project (project_id)")
    projects_ = await work.projects(p)
    if req.mode == "clone":
        pr = work.project_of(projects_, req.project_id or "")
        conn = forges.space_get(p.space.id, req.connection_id or "")
        if conn is None:
            raise ApiError(404, "code.connection_not_found", "no such forge connection in this space")
        if not work.clone_is_primary(conn, req.repo_owner or "", req.repo_name or "", pr):
            raise ApiError(422, "code.not_primary",
                           "in a work space ERI Code opens only the project's primary repository")
        return {**pr, "_conn": conn}
    local = await svc.runner("GET", "/projects", params={"details": "true", "include_worktrees": "false"})
    row = next((x for x in (local or {}).get("results") or []
                if str(x.get("path") or "").strip("/") == (req.path or "").strip("/")), None)
    if row is None:
        raise ApiError(404, "code.project_not_found", "no such folder")
    if req.project_id:
        pr = work.project_of(projects_, req.project_id)
        if not work.matches(row, pr):
            raise ApiError(422, "code.not_primary",
                           "this folder does not hold the project's primary repository")
        return pr
    pr = work.project_for_row(row, projects_)
    if pr is None:
        raise ApiError(422, "code.project_required",
                       "this folder is not the primary repository of one of your projects here")
    return pr


@router.post("/v1/code/sessions")
async def create(req: CreateIn, p: Principal = Depends(require_principal)):
    from .. import project_spaces, spaces
    if req.project_id:
        # SPEC §128: the project names its space; no X-Brain-Space needed
        p = await project_spaces.narrow_for_project(p, req.project_id, required=True)
    svc.require_code(p)
    in_space = getattr(p, "space", None) is not None
    if (req.project_id or req.visibility) and not in_space:
        raise ApiError(422, "code.work_only", "project_id and visibility apply to work spaces")
    if req.mode == "new" and not req.slug:
        raise ApiError(422, "code.slug_required", "mode new needs `slug`")
    if req.mode in ("worktree", "direct") and not req.path:
        raise ApiError(422, "code.path_required", f"mode {req.mode} needs `path`")
    if req.mode == "clone" and (not req.connection_id or not req.repo_owner or not req.repo_name):
        raise ApiError(422, "code.clone_required", "clone needs connection_id, repo_owner and repo_name")

    # Resolve code_mode from legacy parameters
    code_mode, plan_tasks = svc.resolve_mode(req.code_mode, req.session_mode, req.permission_mode, req.plan_tasks)
    if not (req.code_mode or req.session_mode or req.permission_mode):
        # SPEC §857: no level asked: the person's default for new sessions. An automatic default still needs the confirmation
        # of the request (`auto_confirmed`), never applied behind the person's back
        from .. import safety_settings, spaces as _sp
        want = safety_settings.effective(str(_sp.person(p) or p.user_id))["default_autonomy"]
        if want in ("classic", "plan") or (want in ("semi_auto", "full_auto") and req.auto_confirmed):
            code_mode = want

    # Check for legacy auto/bypass without confirmation
    legacy_auto = (req.session_mode == "auto" or req.permission_mode in ("auto", "bypass"))
    if legacy_auto and not req.auto_confirmed:
        raise ApiError(422, "code.auto_confirm", "Auto mode must be confirmed (auto_confirmed: true)")

    # Check for semi_auto/full_auto without confirmation
    if code_mode in ("semi_auto", "full_auto") and not req.auto_confirmed:
        raise ApiError(422, "code.auto_confirm", "Semi-auto and Full-auto modes need confirmation (auto_confirmed: true)")

    # Check for Plan/Task modes on direct sessions (legacy only; code_mode="plan" on direct is allowed)
    if (req.session_mode in ("plan", "task")) and req.mode == "direct":
        raise ApiError(422, "code.mode_workspace", "Plan and Task modes need a git workspace (worktree or new)")

    project = await _work_project(p, req) if in_space else None
    if req.artifact_id:
        from ..artifacts import routes as artifact_routes
        try:
            await artifact_routes.visible(req.artifact_id, p)
        except ApiError:
            raise ApiError(422, "code.artifact_space",
                           "this artifact cannot be read from the project's space: its chat is in another "
                           "space or not visible to you (file the chat in the project first)")
    try:
        person, scope = model_registry.caller(p)
        executor, planner = model_registry.resolve_code(person, req.model, req.planner_model, scope=scope)
        reasoning, planner_reasoning = _start_reasoning(person, req, executor, planner)
    except model_registry.RegistryError as e:
        raise ApiError(422, "code.model", str(e))
    task = req.task.strip()
    title = (req.title or (task.splitlines()[0] if task else _project_title(req)))[:80]
    try:
        clone = None
        fetch_forge = None
        if project is not None:
            conn = project.pop("_conn", None)
            if conn is not None:
                # the space's connection; a linked one reads its person's token now
                await forges.ready(conn)
                clone = {"name": req.path or req.repo_name,
                         "forge": forges.forge_for(conn, req.repo_owner or "", req.repo_name or "")}
        elif req.connection_id:
            conn = forges.get(p.user_id, req.connection_id)
            if conn is None:
                raise ApiError(404, "code.connection_not_found", "no such forge connection")
            if req.mode == "clone":
                await forges.ready(conn)
                clone = {"name": req.path or req.repo_name, "forge": forges.forge_for(conn, req.repo_owner or "", req.repo_name or "")}
            # A local repository's origin supplies owner/repo; runner fetches
            # it without persisting credentials. Clone is the authenticated
            # one-shot path where owner/repo are explicit.

        # Create the session with semi_auto if full_auto was requested
        effective_code_mode = "semi_auto" if code_mode == "full_auto" else code_mode
        out = await svc.create(p, req.mode, task, req.path if req.mode != "new" else None,
                               req.slug if req.mode == "new" else None, req.base, executor, planner,
                               req.check, title, code_mode=effective_code_mode, plan_tasks=plan_tasks,
                               openspec_init=req.openspec_init, clone=clone,
                               fetch=req.fetch, fetch_forge=fetch_forge, project=project,
                               visibility=req.visibility, reasoning=reasoning,
                               planner_reasoning=planner_reasoning, host_off=req.host_off)

        # If full_auto was requested, ask for full_auto approval
        if code_mode == "full_auto":
            if req.mode == "direct":
                # Direct-mode sessions cannot get full_auto
                out["full_auto"] = {"status": "unavailable", "reason": "direct sessions cannot use Full-auto"}
            else:
                try:
                    full_auto_res = await svc.request_full_auto(p, svc.row(out["id"]) or out)
                    out["full_auto"] = full_auto_res
                except ApiError as e:
                    out["full_auto"] = {"status": "unavailable", "reason": e.message}

        if req.artifact_id and out.get("id"):
            svc.update(out["id"], artifacts=json.dumps([req.artifact_id]))
        if in_space:
            out["can_manage"] = True          # its author
        return out
    except ApiError as e:
        raise _mapped(e)


def _start_reasoning(person: str, req: CreateIn, executor: Any, planner: Any):
    """SPEC §125: the reasoning of a new session's models. Sent = validated by
    `model_choice.entry`; absent on a base model = the person's chat default
    (`reasoning_default` / `reasoning_level`, §37.3); an alias (`eri-high`) keeps
    its own thinking (None: the alias as is)."""
    from .. import chat_prefs
    from . import model_choice
    prefs = chat_prefs.get(person)

    def one(m: Any, sent: Optional[str]) -> Optional[str]:
        if m is None:
            return None
        if sent:
            opts = model_choice.options(m.id).get("reasoning_options") or []
            # an option the model lacks -> its default (§831), never an error
            return model_registry.clamp_option(sent, opts, model_choice.options(m.id).get("default_reasoning_option"))
        if model_choice._variant_of(m.id, model_registry.load()):
            return None
        return model_choice.default_option(m.id, prefs, person=person)

    return one(executor, req.reasoning), one(planner, req.planner_reasoning)


def _project_title(req: CreateIn) -> str:
    """Title of a session started without a task, until its first message."""
    if req.mode == "clone":
        return f"{req.repo_owner}/{req.repo_name}"
    return (req.slug if req.mode == "new" else (req.path or "").rstrip("/").split("/")[-1]) or "ERI Code"


def _mapped(e: ApiError) -> ApiError:
    """Runner / paid-model errors under the `code.*` codes the clients know."""
    codes = {"models.budget_exceeded": (402, "code.budget_exceeded"), "disk.low": (507, "code.disk_low")}
    if e.code in codes:
        st, code = codes[e.code]
        return ApiError(st, code, e.message)
    # runner full-access owner errors (403)
    if e.code in ("runner.full_access_owner", "forbidden") and e.status_code == 403:
        return ApiError(403, "code.full_access_owner", e.message)
    # session modes: the runner's codes under `code.*` (code.openspec_consent, code.plan_state…)
    if e.code.split(".")[0] in ("mode", "plan", "openspec", "permission"):
        return ApiError(e.status_code if e.status_code in (404, 409, 422) else 409,
                        "code." + e.code.replace(".", "_"),
                        e.message)
    return e


@router.get("/v1/code/sessions")
async def list_sessions(status: Optional[str] = None, limit: int = Query(50, ge=1, le=200),
                        all_spaces: bool = False, include: Optional[str] = None,
                        p: Principal = Depends(require_principal)):
    if not all_spaces:
        svc.require_code(p)
        rows = [_out(r, p) for r in svc.list_visible(p, status, limit)]
        if include == "cli" and not status:
            # SPEC §253: opt-in, so clients that cannot render a read-only row never get one
            rows = sorted(rows + cli_sync.list_for(p, limit), key=lambda r: r.get("updated") or 0, reverse=True)[:limit]
        return {"results": rows}
    # SPEC §191.5: the personal view lists the sessions of every space together (the phone's way, §78), each
    # work row carrying its `space`. Each space is read with its own reach (`list_visible` = `sees`); a space
    # where the person has no ERI Code is skipped (Personal's Code is the owner's: a member who has it only in
    # a space still lists that one), a space they left is never named. No ERI Code anywhere = the usual refusal.
    from .. import spaces
    rows: List[Dict[str, Any]] = []
    refused: Optional[ApiError] = None
    allowed = False
    for sp, wp in await spaces.reach_principals(p):
        try:
            svc.require_code(wp)
        except ApiError as e:
            if sp is None:
                refused = e
            continue
        allowed = True
        for r in svc.list_visible(wp, status, limit):
            out = _out(r, wp)
            if sp is not None:
                out["space"] = sp
            rows.append(out)
    if not allowed and refused is not None:
        raise refused
    if include == "cli" and not status:
        rows += cli_sync.list_for(p, limit)      # SPEC §253: the personal space's terminal sessions
    rows.sort(key=lambda r: r.get("updated") or 0, reverse=True)
    return {"results": rows[:limit]}


def _out(r: Dict[str, Any], p: Principal, live: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    out = svc.public(r, live)
    if r.get("space_id"):
        out["can_manage"] = svc.can_manage(r, p)
    return out


async def _live(r: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if r["status"] in ("pending_approval", "denied", "error") and not r.get("branch"):
        return None
    try:
        return await svc.runner("GET", f"/sessions/{r['id']}")
    except ApiError:
        return None


@router.get("/v1/code/sessions/{sid}")
async def get_session(sid: str, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    live = await _live(r)
    out = _out(r, p, live)
    if live:
        if r.get("space_id"):
            pr = next((x for x in await work.projects(p) if x["id"] == r.get("project_id")), None)
            out["push_targets"] = work.targets(r["space_id"], live.get("remotes") or [], pr)
        else:
            out["push_targets"] = forges.targets(p.user_id, live.get("remotes") or [])
    return out


class PatchIn(BaseModel):
    visibility: Literal["project", "private"]


@router.patch("/v1/code/sessions/{sid}")
async def patch_session(sid: str, req: PatchIn, p: Principal = Depends(require_principal)):
    """A work session made private or shared with its project (SPEC §55):
    its author or an owner/admin; its conversation follows."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    if not r.get("space_id"):
        raise ApiError(422, "code.work_only", "visibility applies to work spaces")
    _manage(r, p)
    svc.update(sid, visibility=req.visibility)
    svc.conversation_visibility(r, req.visibility)
    return _out(svc.row(sid) or r, p)


def _manage(r: Dict[str, Any], p: Principal) -> None:
    if not svc.can_manage(r, p):
        raise ApiError(403, "code.manage_forbidden", "only its author or a space admin can do this")


@router.get("/v1/code/sessions/{sid}/events")
async def events(sid: str, request: Request, after: int = 0, wait: int = 1, view: int = 0,
                 p: Principal = Depends(require_principal)):
    """Stream a session's events (approval_pending, done, etc).

    view=1: the screen shows this session (the app in the foreground); its approvals
    then show there instead of a push (SPEC §26.3).
    """
    svc.require_code(p)
    svc.owned(sid, p)
    if not wait:
        return await svc.runner("GET", f"/sessions/{sid}/events", params={"after": after, "wait": 0})

    async def stream():
        svc.ATTACHED[sid] = svc.ATTACHED.get(sid, 0) + 1
        if view:
            svc.add_viewer(sid, p)
        try:
            with lifecycle.stream("code_events"):     # SPEC §217: reported, not a turn
                yield ": open\n\n"
                async for ev in svc.runner_events(sid, after, keepalive=True):
                    if await request.is_disconnected() or lifecycle.draining():
                        return      # restarting: the client resumes from `id: seq`
                    if not ev:
                        yield ": ping\n\n"
                        continue
                    yield f"id: {ev.get('seq')}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            if view:
                svc.drop_viewer(sid, p)
            svc.ATTACHED[sid] = max(0, svc.ATTACHED.get(sid, 1) - 1)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    delivery: Literal["prompt", "steer", "follow_up"] = "prompt"
    # SPEC §25.18: the names of already-uploaded files (.uploads/) to attach
    attachments: List[str] = Field(default_factory=list, max_length=10)


async def _send(r: Dict[str, Any], text: str, delivery: str, p: Optional[Principal] = None,
                attachments: Optional[List[str]] = None) -> Dict[str, Any]:
    if r["status"] in svc.CLOSED or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    if p is not None:
        svc.drive(r, p)
    # Per-project budget check (SPEC §106.3)
    if r.get("space_id") and r.get("project_id"):
        from .. import work_budget as wb
        try:
            wb.ensure_runnable(r["space_id"], r["project_id"])
        except ApiError as e:
            raise _mapped(e)
    if r.get("paid"):
        from .. import paid_models
        for m in (r.get("model"), r.get("planner_model")):
            if m and model_registry.is_paid(m):
                try:
                    paid_models.ensure_budget(m.split("@", 1)[0], svc.payer(r))
                except ApiError as e:
                    raise _mapped(e)
    extra = await svc.first_message(r, text)        # SPEC §28.5: {} unless it is the first message
    atts = attachments or []
    body = {"text": text, "delivery": delivery, "context_policy": svc.context_policy(),
            **extra, **svc.driver_fields(r, p)}
    if atts:                                    # empty list stays out: identical to main
        body["attachments"] = atts
    try:
        out = await svc.runner("POST", f"/sessions/{r['id']}/message", body)
    except ApiError as e:
        raise _mapped(e)
    svc.first_message_sent(r, text)
    meta: Dict[str, Any] = {}
    if delivery != "prompt":
        meta["delivery"] = delivery
    if atts:
        meta["attachments"] = atts
    svc.history_add(r.get("conversation_id"), "user", text, meta)
    svc.update(r["id"], status="running" if out.get("started") else r["status"])
    svc.watch(r["id"])
    return out


class ModelIn(BaseModel):
    """SPEC §125: the model of the next prompts. All optional: `model` absent =
    the current one (only the reasoning changes)."""
    model: Optional[str] = Field(None, max_length=120)
    reasoning: Optional[str] = Field(None, max_length=16)
    planner_model: Optional[str] = Field(None, max_length=120)
    planner_reasoning: Optional[str] = Field(None, max_length=16)
    no_planner: bool = False


@router.post("/v1/code/sessions/{sid}/model")
async def set_model(sid: str, req: ModelIn, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    svc.drive(r, p)
    try:
        return await svc.set_model(p, r, req.model, req.reasoning, req.planner_model,
                                   req.planner_reasoning, req.no_planner)
    except ApiError as e:
        raise _mapped(e)


class AdvisorIn(BaseModel):
    enabled: bool
    model: Optional[str] = Field(None, max_length=120)


@router.post("/v1/code/sessions/{sid}/advisor")
async def set_advisor(sid: str, req: AdvisorIn, p: Principal = Depends(require_principal)):
    """SPEC §193: the advisor on/off for this session, with its API model (the next run uses it)."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    svc.drive(r, p)
    try:
        return await svc.set_advisor(p, r, req.enabled, req.model)
    except ApiError as e:
        raise _mapped(e)


@router.post("/v1/code/sessions/{sid}/message")
async def message(sid: str, req: MessageIn, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await _send(r, req.text, req.delivery, p, req.attachments)


# ── uploaded files (SPEC §25.18) ───────────────────────────────────────────


@router.post("/v1/code/sessions/{sid}/files")
async def upload_file(sid: str, request: Request, p: Principal = Depends(require_principal)):
    """One phone file into the session's workspace (`.uploads/`): raw bytes in
    the body, the name in `X-File-Name`. Owner only, as every Code endpoint."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    if r["status"] in svc.CLOSED or r["status"] == "pending_approval":
        raise ApiError(409, "code.state", f"session is {r['status']}")
    name = request.headers.get("x-file-name", "")
    data = await request.body()
    return await svc.runner_bytes("POST", f"/sessions/{sid}/files", data,
                                  headers={"X-File-Name": name})


@router.get("/v1/code/sessions/{sid}/files/{name}")
async def get_file(sid: str, name: str, p: Principal = Depends(require_principal)):
    """One uploaded file back, so the phone can show the images in the chat."""
    svc.require_code(p)
    svc.owned(sid, p)
    return await svc.runner_file(f"/sessions/{sid}/files/{name}")


# ── files the agent shared (SPEC §137) ─────────────────────────────────────

_SPACE_ID = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")


@router.get("/v1/code/sessions/{sid}/shared")
async def shared_files(sid: str, p: Principal = Depends(require_principal)):
    """The files the agent handed to the user with share_file. Same rule as
    the session itself: whoever can see it (owner, space members per
    visibility); anyone else gets 404."""
    svc.require_code(p)
    svc.owned(sid, p)
    return await svc.runner("GET", f"/sessions/{sid}/shared")


@router.get("/v1/code/sessions/{sid}/shared/{fid}")
async def shared_file(sid: str, fid: str, space: str = Query("", max_length=40),
                      p: Principal = Depends(require_principal)):
    """One shared file, streamed through (never read whole into memory).
    `?space=` names the work space for a plain download link, which cannot
    send X-Brain-Space; membership is checked exactly as with the header."""
    if getattr(p, "space", None) is None and _SPACE_ID.fullmatch(space or ""):
        from .. import spaces
        p = await spaces.apply(p, space)
    svc.require_code(p)
    svc.owned(sid, p)
    if not (len(fid) == 12 and all(ch in "0123456789abcdef" for ch in fid)):
        raise ApiError(404, "share.missing", "no such shared file")
    return await svc.runner_stream(f"/sessions/{sid}/shared/{fid}")


class ResumeIn(BaseModel):
    text: str = Field("Continue where you left off.", min_length=1, max_length=2000)


@router.post("/v1/code/sessions/{sid}/resume")
async def resume(sid: str, req: Optional[ResumeIn] = None, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await _send(r, (req or ResumeIn()).text, "prompt", p)


@router.post("/v1/code/sessions/{sid}/abort")
async def abort(sid: str, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await svc.runner("POST", f"/sessions/{r['id']}/abort")


@router.post("/v1/code/sessions/{sid}/compact")
async def compact(sid: str, p: Principal = Depends(require_principal)):
    """«Compatta ora»: the engine condenses its context between runs; the
    result arrives on the event stream (`step` kind compaction, `context_usage`)."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    if r["status"] in svc.CLOSED or r["status"] in ("pending_approval", "denied", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    return await svc.runner("POST", f"/sessions/{r['id']}/compact")


class NetAccessIn(BaseModel):
    enable: bool = False


@router.post("/v1/code/sessions/{sid}/net-access")
async def net_access(sid: str, req: NetAccessIn, p: Principal = Depends(require_principal)):
    """«Revoca internet» (SPEC §138.2): the exfiltration guard is back at once,
    no approval (it only takes power away). Allowing internet for the session
    happens only on the approval card («Consenti per la sessione»)."""
    from .. import spaces
    svc.require_code(p)
    r = svc.owned(sid, p)
    if req.enable:
        raise ApiError(403, "code.net_approval", "allow internet for the session from the approval card")
    if r["status"] in svc.CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    return await svc.runner("POST", f"/sessions/{r['id']}/net-access", {"enable": False, "by": spaces.person(p)})


@router.post("/v1/code/sessions/{sid}/host-access")
async def host_access(sid: str, req: HostAccessIn, p: Principal = Depends(require_principal)):
    """Enable or disable host access for a session. Revoke (enable=False) needs no
    approval; enable=True requires phone approval after a dry run."""
    from .. import spaces
    svc.require_code(p)
    r = svc.owned(sid, p)
    if r["status"] in svc.CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    if not req.enable:
        return await svc.runner("POST", f"/sessions/{r['id']}/host-access",
                               {"enable": False, "by": spaces.person(p)})
    # SPEC §143: in a work space the person asking drives the session (the
    # host actions' approvals then reach their phone, not a previous member's)
    svc.drive(r, p)
    try:
        return await svc.request_host_access(p, r, req.reason)
    except svc.RunnerError as e:
        if e.code == "host.forbidden":
            raise ApiError(403, "code.host_forbidden", e.message)
        if e.code == "host.approval":
            raise ApiError(403, "code.host_approval", e.message)
        raise


class DirectExecIn(BaseModel):
    command: str = Field(min_length=1, max_length=20000)


@router.post("/v1/code/sessions/{sid}/direct-exec")
async def direct_exec(sid: str, req: DirectExecIn, p: Principal = Depends(require_principal)):
    """`!<command>` (SPEC §27.10): runs on the server exactly like host_exec,
    except the owner's own freshly-typed `!` keystroke IS the approval, so
    the phone-approval wait is skipped — nothing else is (same host_allowed
    gate, same hard refusals, same code-hostd broker, same audit trail).

    `require_owner`, not `require_code`, is deliberate: `require_code` also
    admits a work-space member (an owner/admin of the SPACE, or anyone with
    the `code` flag) through its other branch, and the owner's instruction
    (2026-11-12) was explicit — the ! bypass is the account owner's alone,
    personal space only, never a space session, never a space member even
    when they are driving the session or are its admin. `owned` then proves
    this exact session really belongs to `p` (not merely that `p` is SOME
    owner somewhere); the session-level `space_id` guard in
    `svc.request_direct_exec` double-checks the same fact one layer down,
    and code-runner's own `direct_exec` checks it again against its own
    `Session.owner` — three independent checks of the one fact that must
    never be wrong, because each layer only trusts what IT can verify, never
    what the layer before it says it already verified."""
    if getattr(p, "space", None) is not None:
        # Explicit on purpose, ahead of `require_owner`: a space principal's
        # `user_id` is the space's own scope id (`spaces.space_principal`),
        # a different namespace from `CODE_OWNERS`'s real people, so
        # `require_owner` already refuses it — this just says so without
        # depending on that namespace never colliding.
        raise ApiError(403, "code.direct_exec_space", "the ! bypass is never available in a work space")
    svc.require_owner(p)
    r = svc.owned(sid, p)
    if r.get("space_id"):
        raise ApiError(403, "code.direct_exec_space", "the ! bypass is never available in a work space")
    if r["status"] in svc.CLOSED or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    out = await svc.request_direct_exec(p, r, req.command)
    svc.history_add(r.get("conversation_id"), "user", f"!{req.command}", {"direct_exec": True})
    return out


@router.get("/v1/code/sessions/{sid}/diff")
async def diff(sid: str, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await svc.runner("GET", f"/sessions/{r['id']}/diff")


@router.post("/v1/code/sessions/{sid}/check")
async def check(sid: str, p: Principal = Depends(require_principal)):
    """«Run the check»: the session's check command in its sandbox (also an
    event `check` on the stream)."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    if r["status"] in svc.CLOSED or r["status"] in svc.ACTIVE or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    try:
        return await svc.runner("POST", f"/sessions/{sid}/check", timeout=660)
    except svc.RunnerError as e:
        if e.code == "check.none":
            raise ApiError(422, "code.check_none", "this session has no check command")
        raise


@router.get("/v1/code/sessions/{sid}/pr")
async def pr_status_route(sid: str, p: Principal = Depends(require_principal)):
    """Fetch and cache PR status of the session."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await svc.pr_status(r)


class MergeIn(BaseModel):
    method: Optional[Literal["squash", "merge", "rebase"]] = None


@router.post("/v1/code/sessions/{sid}/merge")
async def merge(sid: str, req: MergeIn, p: Principal = Depends(require_principal)):
    """Request merge approval for the PR. Requires PR to be merge_ready."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await svc.request_merge(p, r, req.method)


@router.post("/v1/code/sessions/{sid}/extend")
async def extend(sid: str, p: Principal = Depends(require_principal)):
    """Extend session budget (time and calls)."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    return await svc.extend_session(p, r)


class DecisionIn(BaseModel):
    decision: Literal["approve", "deny"]
    nonce: str = Field(min_length=1, max_length=64)
    remember: bool = False


@router.post("/v1/code/sessions/{sid}/approvals/{request_id}")
async def decide(sid: str, request_id: str, req: DecisionIn, p: Principal = Depends(require_principal)):
    """Same decision as `POST /v1/app/approvals/{id}` (approver token, nonce,
    single use, TTL), addressed by the runner's request id."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    aid = json.loads(r.get("approvals") or "{}").get(request_id)
    if not aid:
        raise ApiError(404, "approvals.not_found", "approval request not found")
    if req.remember and req.decision == "approve":
        svc.REMEMBER[aid] = True
    return await approvals.decide(p, aid, req.decision, req.nonce)


@router.post("/v1/code/sessions/{sid}/secrets/{request_id}")
async def project_secret(sid: str, request_id: str, request: Request, p: Principal = Depends(require_principal)):
    """The person's card for a project secret (design 2026-11-17 §13.2): the value goes to code-runner's sealed store and its
    scrubber, NOT to the engine and not to the model. The body is read by hand (a validation error would send it back); the
    value is never logged, stored here or returned. Only the person's own interactive session, the session's own owner, no work
    space. Off unless `SECRET_CARD=1`."""
    from .. import secret_card
    if not secret_card.enabled() or not re.fullmatch(r"[0-9a-f]{32}", request_id or ""):
        raise ApiError(404, "not_found", "not found")
    svc.require_code(p)
    uid = secret_card.require_person(p)
    r = svc.owned(sid, p)
    if getattr(p, "space", None) is not None or r.get("space_id") or str(r.get("owner") or "") != uid:
        raise ApiError(403, "code.secret_owner_only", "only the session's owner can answer this card")
    raw = await request.body()
    try:
        d = json.loads(raw) if 0 < len(raw) <= 16384 else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise ApiError(422, "code.secret_body", "expected a JSON object")
    body = {"value": d["value"] if isinstance(d.get("value"), str) else "", "cancel": d.get("cancel") is True}
    try:
        return await svc.runner("POST", f"/sessions/{sid}/secrets/{request_id}", body)
    finally:
        body["value"] = ""


class HostAccessIn(BaseModel):
    enable: bool
    reason: str = Field("", max_length=300)


class FinishIn(BaseModel):
    action: Literal["keep", "discard", "pr", "publish"]
    message: str = Field("", max_length=2000)
    keep_worktree: bool = False
    pr_title: str = Field("", max_length=200)
    pr_body: str = Field("", max_length=6000)
    # pr: which remote/connection (default: origin, else the first match);
    # publish (new projects): the connection, repo name/owner, visibility
    connection_id: Optional[str] = Field(None, max_length=40)
    remote: Optional[str] = Field(None, max_length=100)
    repo_name: Optional[str] = Field(None, max_length=100)
    repo_owner: Optional[str] = Field(None, max_length=100)
    private: bool = True


_FORGE_FIELDS = {"connection_id", "remote", "repo_name", "repo_owner", "private"}


@router.post("/v1/code/sessions/{sid}/finish")
async def finish(sid: str, req: FinishIn, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    if req.action == "pr":
        return await svc.request_pr(p, r, req.model_dump(exclude={"action"}))
    if req.action == "publish":
        return await svc.request_publish(p, r, req.model_dump(exclude={"action"}))
    if req.action == "keep" and req.keep_worktree:
        return await svc.close_keep(sid, r, req.message)
    out = await svc.runner("POST", f"/sessions/{sid}/finish", req.model_dump(exclude=_FORGE_FIELDS),
                           timeout=180)
    svc.update(sid, status="discarded" if req.action == "discard" else "finished")
    svc.history_add(r.get("conversation_id"), "assistant",
                    f"[{req.action}] {out.get('branch') or ''} {out.get('commit') or ''}".strip(),
                    {"code": {"finished": out}})
    await svc.closed(svc.row(sid) or r, out)
    return out


@router.get("/v1/code/sessions/{sid}/plan")
async def plan(sid: str, p: Principal = Depends(require_principal)):
    """The OpenSpec plan of a Plan/Task session: state, tasks with progress,
    proposal / design / tasks / delta specs (Markdown)."""
    svc.require_code(p)
    svc.owned(sid, p)
    try:
        return await svc.runner("GET", f"/sessions/{sid}/plan")
    except ApiError as e:
        raise _mapped(e)


class ReviewIn(BaseModel):
    action: Literal["approve", "revise", "reject"]
    feedback: str = Field("", max_length=6000)


@router.post("/v1/code/sessions/{sid}/plan/review")
async def plan_review(sid: str, req: ReviewIn, p: Principal = Depends(require_principal)):
    """«Approva» / «Chiedi modifiche» (free-text feedback → the agent revises,
    still read-only) / «Rifiuta» of a proposed plan."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    if r["status"] in svc.CLOSED or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")
    svc.drive(r, p)
    try:
        out = await svc.runner("POST", f"/sessions/{sid}/plan/review", req.model_dump())
    except ApiError as e:
        raise _mapped(e)
    return await svc.on_review(r, req.action, req.feedback, out)


class ModeIn(BaseModel):
    # Code modes (SPEC ticket #42): the new unified mode system
    code_mode: Optional[Literal["classic", "plan", "semi_auto", "full_auto"]] = None
    plan_tasks: Optional[bool] = None
    openspec_init: bool = False
    auto_confirmed: bool = False
    # Legacy: session_mode and permission_mode (mapped to code_mode); kept for backwards compatibility
    session_mode: Optional[Literal["classic", "plan", "task", "auto"]] = None
    # SPEC §25.17: the permission mode, switchable at any time (also mid-run)
    permission_mode: Optional[Literal["ask", "auto", "plan", "bypass"]] = None
    confirmed: bool = False


@router.post("/v1/code/sessions/{sid}/mode")
async def set_mode(sid: str, req: ModeIn, p: Principal = Depends(require_principal)):
    """`code_mode`: switch to classic/plan/semi_auto/full_auto. `session_mode`/`permission_mode`:
    legacy modes (mapped to code_mode). The person who switches drives the next approvals."""
    svc.require_code(p)
    r = svc.owned(sid, p)
    if r["status"] in svc.CLOSED or r["status"] in ("pending_approval", "error"):
        raise ApiError(409, "code.state", f"session is {r['status']}")

    # Count how many mode fields are provided
    mode_fields = sum([req.code_mode is not None, req.session_mode is not None, req.permission_mode is not None])
    if mode_fields != 1:
        raise ApiError(422, "code.mode_field", "send code_mode")

    # Handle full_auto mode separately (both direct code_mode and legacy permission_mode="bypass")
    if req.code_mode == "full_auto":
        return await svc.request_full_auto(p, r)

    # Map legacy modes to code_mode
    if req.code_mode:
        effective_code_mode = req.code_mode
        effective_plan_tasks = req.plan_tasks  # Keep as None if not provided
    else:
        # For legacy modes: session_mode "task" → plan_tasks True; permission_mode "bypass" → full_auto
        effective_code_mode, effective_plan_tasks = svc.resolve_mode(None, req.session_mode, req.permission_mode,
                                                                       req.plan_tasks if req.plan_tasks is not None else (True if req.session_mode == "task" else None))
        # If mapping resulted in full_auto, handle approval flow
        if effective_code_mode == "full_auto":
            return await svc.request_full_auto(p, r)

    svc.drive(r, p)
    try:
        payload = {"code_mode": effective_code_mode,
                   "openspec_init": req.openspec_init,
                   "confirmed": bool(req.confirmed or req.auto_confirmed)}
        # Only include plan_tasks if explicitly set (not None)
        if effective_plan_tasks is not None:
            payload["plan_tasks"] = bool(effective_plan_tasks)
        out = await svc.runner("POST", f"/sessions/{sid}/mode", payload)
    except ApiError as e:
        raise _mapped(e)

    if out.get("changed"):
        svc.update(sid, code_mode=out.get("code_mode") or effective_code_mode,
                   session_mode=out.get("session_mode") or "classic")
        svc.history_add(r.get("conversation_id"), "user",
                        svc.t("permission_switched", mode=svc.mode_label(out.get("code_mode") or effective_code_mode)),
                        {"code": {"mode": {k: out.get(k) for k in ("code_mode", "from")}}})
    return out


@router.get("/v1/code/maintenance")
async def maintenance(p: Principal = Depends(require_principal)):
    svc.personal_only(p)
    svc.require_owner(p)
    return await svc.maintenance(p.user_id)


class GcIn(BaseModel):
    delete_branches: List[str] = Field(default_factory=list, max_length=200)


@router.post("/v1/code/maintenance/gc")
async def gc(req: Optional[GcIn] = None, p: Principal = Depends(require_principal)):
    svc.personal_only(p)
    svc.require_owner(p)
    return await svc.request_gc(p, (req or GcIn()).delete_branches)


@router.delete("/v1/code/sessions/{sid}")
async def delete(sid: str, p: Principal = Depends(require_principal)):
    svc.require_code(p)
    r = svc.owned(sid, p)
    _manage(r, p)
    if r["status"] not in ("pending_approval", "denied", "error") or r.get("branch"):
        try:
            await svc.runner("DELETE", f"/sessions/{sid}")
        except ApiError as e:
            if e.code != "session.not_found":
                raise
    svc.update(sid, status="deleted")
    return {"deleted": True}


@router.post("/v1/code/internal/forge-token")
async def forge_token(request: Request, body: Dict[str, Any] = Body(default={})):
    """code-runner only (bearer CODE_RUNNER_TOKEN): the Forgejo connection for a
    session's repository, to read its PR/CI and merge after the phone approval
    (SPEC §97.4). Personal session: the owner's own connections; work session: the
    space's connections, project primary only (SPEC §55)."""
    want = svc.cfg().get("token") or ""
    got = request.headers.get("authorization") or ""
    if not want or not hmac.compare_digest(got.encode(), f"Bearer {want}".encode()):
        raise ApiError(401, "code.runner_only", "code-runner's bearer required")
    sid = str(body.get("session_id") or "")
    r = svc.row(sid) if sid else None
    if r is None or r.get("status") in ("discarded", "denied", "deleted"):
        raise ApiError(404, "code.no_session", "no ERI Code session with this id")
    # A `finished` session IS allowed: a PR session is finished while its CI is watched
    remotes = [{"name": str(x.get("name") or ""), "url": str(x.get("url") or "")}
               for x in (body.get("remotes") or [])[:20] if isinstance(x, dict)]
    if r.get("space_id"):
        # Work session: the space's connections only, project primary repo only
        try:
            pr = work.project_of(await work.projects(svc.principal_of(r)), str(r.get("project_id") or ""))
        except Exception:  # noqa: BLE001 - no project, no target: never another connection
            log.info("forge_token: no project for work session %s", r.get("id"))
            pr = None
        ts = work.targets(r["space_id"], remotes, pr)
    else:
        # Personal session: the owner's connections
        ts = forges.targets(r["owner"], remotes)
    # Filter to Forgejo only
    ts = [t for t in ts if t["provider"] == "forgejo"]
    # Find the first working connection
    for t in ts:
        conn = (forges.space_get(r["space_id"], t["connection_id"]) if r.get("space_id")
                else forges.get(r["owner"], t["connection_id"]))
        if conn is None:
            continue
        try:
            await forges.ready(conn)
            log.info("forge_token: Forgejo connection %s for %s/%s, session %s",
                     conn["id"], t["owner"], t["repo"], r.get("id"))
            return {"forge": forges.forge_for(conn, t["owner"], t["repo"])}
        except ApiError:
            continue
    raise ApiError(404, "code.no_forge", "no Forgejo connection of this session matches its remotes")


@router.get("/v1/code/internal/priority")
async def priority(request: Request):
    want = svc.cfg()["priority_token"]
    got = request.headers.get("authorization", "")
    got = got[7:] if got.lower().startswith("bearer ") else ""
    if not want or not hmac.compare_digest(want.encode(), got.encode()):
        raise ApiError(401, "auth.invalid", "invalid priority token")
    return {"interactive": svc.interactive_turns()}


# the session board (SPEC §779): its routes live in their own module, on the same router
from . import board_routes  # noqa: E402

router.include_router(board_routes.router)
