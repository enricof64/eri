# SPDX-License-Identifier: MPL-2.0
"""code-runner control API (internal: brain-assist only, bearer CODE_RUNNER_TOKEN).

    GET  /health                      liveness + config problems
    GET  /projects                    picker: folders of the root (git/non-git, branch, dirty)
    POST /sessions                    create {owner, actor?, mode: worktree|new|direct|clone, path|slug|clone, task,
                                      model, models, fetch?, fetch_forge?, graph_repo?, ...}
    GET  /sessions[?owner=]           list
    GET  /sessions/{id}               state
    GET  /sessions/{id}/events        SSE (`?after=<seq>`; `?wait=0` = JSON snapshot)
    POST /sessions/{id}/message       {text, delivery: prompt|steer|follow_up, driver?, driver_manager?}
    POST /sessions/{id}/direct-exec   {command, by} `!<command>` (SPEC §27.10): host_exec's own path, minus
                                      the phone-approval wait — `by` must be this session's own owner,
                                      proven again here (never on brain-assist's word alone)
    POST /sessions/{id}/abort
    POST /sessions/{id}/compact       condense the engine's context now (idle sessions; 409 otherwise)
    POST /sessions/{id}/approvals/{rid}  {approved, reason?, remember?, by?, retry_after_s?} (remember: SPEC
                                       §97.5, §138.2; retry_after_s: the approval limit, §171)
    GET  /sessions/{id}/pr            the PR of the session branch: CI, mergeability (SPEC §97.4)
    POST /sessions/{id}/merge         {method?, expected_sha?, by?, approval_id?} after the phone approval
    POST /sessions/{id}/extend        {by?} «+1 h»: the session's limits grow (SPEC §97.3)
    GET  /sessions/{id}/diff
    GET  /sessions/{id}/browse        ?path= one folder of the session's workspace (read-only, SPEC §147)
    GET  /sessions/{id}/browse/file   ?path=&mode=preview|download one file of it, streamed
    GET  /browse                      ?folder=&path= one folder of a project folder of the root (SPEC §147)
    GET  /browse/file                 ?folder=&path=&mode=preview|download one file of it, streamed
    POST /sessions/{id}/check
    POST /sessions/{id}/finish        {action: keep|discard|pr|publish, message?, keep_worktree?, forge?}
    GET  /sessions/{id}/plan          the OpenSpec plan: state, tasks, proposal/design/tasks/specs (§25.16)
    POST /sessions/{id}/plan/review   {action: approve|revise|reject, feedback?}
    GET  /sessions/{id}/board         the session board (SPEC §779; 404 board.disabled when CODE_BOARD is off)
    GET  /sessions/{id}/board/preview ?card=&to= what a delegation would send, and what to confirm first (§779.6)
    POST /sessions/{id}/board/ops     {rev, ops[<=20]} the closed op set; 409 board.stale
    POST /sessions/{id}/mode          {code_mode: classic|plan|semi_auto|full_auto, plan_tasks?, openspec_init?,
                                       confirmed?, approval_id?, dry_run?, by?} (§25.22); the older
                                       {session_mode} is mapped
    POST /sessions/{id}/model         {model, models, planner_model?, keep_planner?, note?} the model of the
                                       next run, between prompts (SPEC §125; 409 while working)
    POST /sessions/{id}/permission    {permission_mode: ask|auto|plan|bypass, confirmed?}: the older endpoint,
                                       mapped onto the modes (§25.22)
    POST /sessions/{id}/host-access   {enable, by, approval_id?, reason?, dry_run?, manager?} (§27.9, §143)
    POST /sessions/{id}/net-access    {enable: false, by} «Revoca internet» (§138.2; on = the approval card)
    DELETE /sessions/{id}
    GET  /slots                       the GPU slot (running + queue)
    POST /selftest/egress             sandbox egress check (internet blocked, LLM reachable)
    POST /egress-tokens               {sid: local-…, models, ttl_s?} an egress token for a LOCAL `eri` session
                                      (SPEC §93.5): brain-assist relays the CLI's model calls with it
    GET  /maintenance                 disk space, stale worktrees, last cleanup (P3)
    POST /maintenance/gc              {days?, delete_branches?, dry_run?} stale-worktree cleanup
    POST /maintenance/reconcile       kill sandboxes no live run owns
    POST /forks/scan                  {project?|key?, prs?, fresh?} local forks of a project (SPEC §86)
    POST /forks/cleanup               {project?|key?, paths?, prs?, dry_run?, who?} remove merged, clean forks
    GET  /forks/log                   the last cleanup steps
    POST /forks/graph                 {project, include?, limit?, days?, prs?} the fork graph, laid out (SPEC §87)
    POST /forks/commit                {project, sha} one commit: message, author, date, files
    POST /python/run                  {code, scope?, inputs?: [{name, data}], timeout_s?} ERI Chat's
                                      `python` tool: one network-less run (SPEC §158)
    POST /python/bridge/start         {code, prelude, tools, timeout_s?, max_calls?} Code Mode (brain-assist SPEC §997):
    POST /python/bridge/<id>/reply    {ok, text}   a program that asks brain-assist for read-only tool calls,
    POST /python/bridge/<id>/abort                 step by step; every connection is brain-assist's
    GET  /python/status               package environment, warm pool, limits, counters
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Literal, Optional

import mimetypes
import os
import httpx

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import __version__, gateway, browse, forkgraph, forks, hostd, maps, maps_auto, paths, pybridge, pyexec, sandbox, tokens, workspace
from .config import docker_problem, root_problem, settings
from .board import BoardError
from .forges import ForgeError
from .modes import PlanError
from .paths import PathError
from .sessions import FullAccessDenied, Manager, MergeRefused, ModeError, SessionBusy
from .workspace import DiskLow, GitError

log = logging.getLogger("code-runner")

MANAGER: Optional[Manager] = None


def manager() -> Manager:
    global MANAGER
    if MANAGER is None:
        MANAGER = Manager()
    return MANAGER


@asynccontextmanager
async def _lifespan(_app):
    m = manager()
    hostd.warn_if_key_in_environment(log)
    try:
        n = m.load_all()
        if n:
            log.info("sessions loaded: %d", n)
        if settings().engine == "pi" and m.engine_factory == m._docker_engine:
            await sandbox.unpause_labelled()      # left paused by a crash during a runner git call
            k = await sandbox.kill_labelled()
            if k:
                log.warning("leftover sandboxes killed: %d", k)
    except Exception:  # noqa: BLE001
        log.exception("startup recovery")
    try:
        # SPEC §181: maps jobs wait while an ERI Code prompt runs; a restart
        # fails the jobs it interrupted
        q = maps.queue()
        q.busy = m.any_busy
        q.recent = maps_auto.recent_source(m.maps_sessions)     # P2: the «why» of the recent work
        q.on_done = maps_auto.record_run                         # SPEC §181.16: the project's budget
        n = await asyncio.to_thread(q.recover)
        if n:
            log.warning("maps jobs interrupted by the restart: %d", n)
    except Exception:  # noqa: BLE001
        log.exception("maps recovery")
    loop_task = None
    if m.engine_factory == m._docker_engine and settings().reconcile_s > 0:
        loop_task = asyncio.get_running_loop().create_task(m.maintenance_loop())
    if m.engine_factory == m._docker_engine:
        # SPEC §181.15: the automatic refresh of `maps.auto` projects
        maps_auto.scheduler().start()
    if m.engine_factory == m._docker_engine and settings().py_enabled:
        # SPEC §158: prepare the package environment and the warm worker now,
        # so the first `python` call of the day does not pay for them
        pyexec.pool().refill()
    yield
    if loop_task is not None:
        loop_task.cancel()
    maps_auto.reset()
    await pyexec.pool().shutdown()
    await pybridge.shutdown()


# SPEC §788: no interactive docs unless ERI_API_DOCS=1 (the runner is only reachable inside the compose network).
_DOCS_OFF = {} if (os.getenv("ERI_API_DOCS") or "").strip().lower() in ("1", "true", "yes", "on") \
    else {"docs_url": None, "redoc_url": None, "openapi_url": None}
app = FastAPI(title="code-runner", version=__version__, lifespan=_lifespan, **_DOCS_OFF)


def _auth(request: Request) -> None:
    want = settings().token
    got = request.headers.get("authorization", "")
    got = got[7:] if got.lower().startswith("bearer ") else ""
    if not want or not hmac.compare_digest(want.encode(), got.encode()):
        raise HTTPException(401, {"code": "runner.auth", "message": "invalid runner token"})


def _err(status: int, code: str, msg: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": msg}}, status_code=status)


@app.exception_handler(HTTPException)
async def _http(_req, exc: HTTPException):
    d = exc.detail if isinstance(exc.detail, dict) else {"code": f"http.{exc.status_code}",
                                                        "message": str(exc.detail)}
    return _err(exc.status_code, d.get("code", "error"), d.get("message", ""))


@app.exception_handler(PathError)
async def _path(_req, exc: PathError):
    status = 404 if exc.code in ("path.not_found", "code.file_missing", "share.missing", "browse.not_found") \
        else 403 if exc.code == "browse.locked" else 413 if exc.code == "browse.too_large" \
        else 409 if exc.code.endswith("exists") else 422
    return _err(status, exc.code, str(exc))


@app.exception_handler(ModeError)
async def _mode(_req, exc: ModeError):
    return _err(exc.status, exc.code, str(exc)[:300])


@app.exception_handler(BoardError)
async def _board(_req, exc: BoardError):
    status = {"board.stale": 409, "board.busy": 409, "board.disabled": 404, "board.closed": 409,
              "board.unavailable": 409, "board.preview_required": 409, "board.swap_required": 409,
              "board.private": 403}.get(exc.code, 422)
    return _err(status, exc.code, exc.message[:300])


@app.exception_handler(PlanError)
async def _plan(_req, exc: PlanError):
    return _err(409, "plan.state", str(exc)[:300])


@app.exception_handler(DiskLow)
async def _disk(_req, exc: DiskLow):
    return _err(507, "disk.low", str(exc)[:300])


@app.exception_handler(GitError)
async def _git(_req, exc: GitError):
    return _err(500, "runner.git", str(exc)[:300])


@app.exception_handler(KeyError)
async def _key(_req, exc: KeyError):
    return _err(404, "session.not_found", "no such session")


@app.exception_handler(FullAccessDenied)
async def _full_access(_req, exc: FullAccessDenied):
    return _err(403, "runner.full_access_owner", str(exc)[:300])


@app.exception_handler(PermissionError)
async def _perm(_req, exc: PermissionError):
    return _err(403, "forbidden", str(exc)[:300])


@app.exception_handler(ValueError)
async def _val(_req, exc: ValueError):
    return _err(422, "request.invalid", str(exc)[:300])


@app.exception_handler(ForgeError)
async def _forge(_req, exc: ForgeError):
    return _err(422, "forge.invalid", str(exc)[:300])


@app.exception_handler(MergeRefused)
async def _merge_refused(_req, exc: MergeRefused):
    return _err(exc.status, exc.code, exc.message[:300])


@app.exception_handler(SessionBusy)
async def _busy(_req, exc: SessionBusy):
    return _err(409, "session.running", str(exc)[:300])


@app.exception_handler(RuntimeError)
async def _rt(_req, exc: RuntimeError):
    return _err(409, "session.state", str(exc)[:300])


@app.get("/health")
async def health():
    s = settings()
    problems = [p for p in (root_problem(s), docker_problem(s)) if p]
    if len(s.egress_key) < 32:
        problems.append("CODE_EGRESS_KEY missing or shorter than 32 chars")
    if not s.token:
        problems.append("CODE_RUNNER_TOKEN missing")
    disk = await asyncio.to_thread(workspace.disk, s)
    if not disk.get("ok"):
        problems.append("free space on the projects share below the minimum")
    return {"status": "ok" if not problems else "degraded", "version": __version__,
            "engine": s.engine, "problems": problems, "disk": disk}


@app.get("/projects", dependencies=[Depends(_auth)])
async def projects(include_worktrees: bool = False, details: bool = False, group_forks: bool = True):
    if root_problem():
        raise HTTPException(503, {"code": "runner.root", "message": root_problem()})
    rows = await asyncio.to_thread(paths.listing, include_worktrees, details, None, group_forks)
    return {"root": settings().root, "results": rows}


class PrepareIn(BaseModel):
    """«Nuovo progetto» (SPEC §112): `clone` = the forge repo into the root
    (`forge` as in clone sessions, token for that one git process, never
    stored; `upstream_url` for a fork), `init` = a plain folder."""
    name: str = Field(..., min_length=1, max_length=100)
    kind: Literal["clone", "init"]
    forge: Optional[Dict[str, Any]] = Field(None, repr=False)
    upstream_url: str = Field("", max_length=500)
    git_init: bool = True


@app.post("/projects/prepare", dependencies=[Depends(_auth)])
async def projects_prepare(req: PrepareIn):
    if root_problem():
        raise HTTPException(503, {"code": "runner.root", "message": root_problem()})
    if req.kind == "init":
        return await asyncio.to_thread(workspace.prepare_init, req.name, req.git_init)
    from .forges import from_dict
    forge = from_dict(req.forge)
    if forge is None or not forge.repo:
        raise HTTPException(422, {"code": "clone.forge", "message": "clone needs the forge repository"})
    await asyncio.to_thread(workspace.ensure_disk)
    return await asyncio.to_thread(workspace.prepare_clone, req.name, forge, req.upstream_url)


# ── local forks (SPEC §86) ──────────────────────────────────────────────────


class PrHint(BaseModel):
    """A pull request of a branch, as brain-assist read it on the forge."""
    number: int = 0
    url: str = Field("", max_length=500)
    state: Literal["open", "closed", "merged", ""] = ""
    merged: bool = False
    head_sha: str = Field("", max_length=64, pattern=r"^[0-9a-fA-F]*$")
    title: str = Field("", max_length=300)


class ForksIn(BaseModel):
    project: Optional[str] = Field(None, max_length=300)
    key: Optional[str] = Field(None, max_length=300)
    # {remote key: {branch: PrHint}}
    prs: Dict[str, Dict[str, PrHint]] = Field(default_factory=dict)
    fresh: bool = False


class ForksCleanIn(ForksIn):
    paths: List[str] = Field(default_factory=list, max_length=500)
    dry_run: bool = False
    who: str = Field("", max_length=64)


def _forks_target(req: ForksIn) -> None:
    if root_problem():
        raise HTTPException(503, {"code": "runner.root", "message": root_problem()})
    if req.project:
        paths.resolve(req.project)          # inside the root, or 422/404


def _prs(req: ForksIn) -> Dict[str, Any]:
    return {k: {b: v.model_dump() for b, v in m.items()} for k, m in req.prs.items()}


@app.post("/forks/scan", dependencies=[Depends(_auth)])
async def forks_scan(req: ForksIn):
    _forks_target(req)
    m = manager()
    out = await asyncio.to_thread(forks.scan, req.project, req.key, _prs(req), req.fresh, None,
                                  m.fork_sessions())
    return {**out, "autoclean": {"enabled": settings().forks_autoclean, "last_run": m.maint["last_forks"],
                                 "last_result": m.maint["last_forks_result"]},
            "stale_days": settings().forks_stale_days}


@app.post("/forks/cleanup", dependencies=[Depends(_auth)])
async def forks_cleanup(req: ForksCleanIn):
    _forks_target(req)
    if not (req.project or req.key):
        raise HTTPException(422, {"code": "forks.project_required", "message": "name the project (project or key)"})
    return await asyncio.to_thread(forks.cleanup, req.project, req.key, req.paths, _prs(req), req.dry_run,
                                   None, manager().fork_sessions(), req.who)


class GraphIn(BaseModel):
    project: str = Field(min_length=1, max_length=300)
    include: List[Literal["active", "merged", "abandoned"]] = Field(default_factory=lambda: ["active", "abandoned"],
                                                                    max_length=3)
    limit: int = Field(300, ge=10, le=forkgraph.MAX_LIMIT)
    days: Optional[float] = Field(None, gt=0, le=3650)
    prs: Dict[str, Dict[str, PrHint]] = Field(default_factory=dict)


@app.post("/forks/graph", dependencies=[Depends(_auth)])
async def forks_graph(req: GraphIn):
    _forks_target(req)
    prs = {k: {b: v.model_dump() for b, v in m.items()} for k, m in req.prs.items()}
    return await asyncio.to_thread(forkgraph.graph, req.project, req.include, req.limit, req.days, prs, None,
                                   manager().fork_sessions())


class CommitIn(BaseModel):
    project: str = Field(min_length=1, max_length=300)
    sha: str = Field(pattern=r"^[0-9a-fA-F]{7,40}$")


@app.post("/forks/commit", dependencies=[Depends(_auth)])
async def forks_commit(req: CommitIn):
    _forks_target(req)
    try:
        return await asyncio.to_thread(forkgraph.commit, req.project, req.sha)
    except KeyError:
        raise HTTPException(404, {"code": "commit.not_found", "message": "no such commit in this project"})


@app.get("/forks/log", dependencies=[Depends(_auth)])
async def forks_log(limit: int = Query(50, ge=1, le=500)):
    return {"results": forks.history(None, limit)}


class ModelSpec(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    context_window: int = 122880
    max_tokens: int = 16384
    vision: bool = False
    # SPEC §372: a paid / cloud model (its window is real: the owner's cloud margin applies, not the local one)
    cloud: bool = False
    # SPEC §125: a model + reasoning choice — the egress proxy sends `upstream`
    # with these template parameters for `id`
    upstream: Optional[str] = Field(None, max_length=120)
    chat_template_kwargs: Optional[Dict[str, Any]] = None
    # SPEC §199: the person's sampling profile (temperature, top_p, top_k, presence_penalty): the
    # egress proxy sets them on every request of the session
    sampling: Optional[Dict[str, float]] = None


class SkillFile(BaseModel):
    """A text file a skill bundles (SPEC §184): data next to its SKILL.md.
    The path is checked again when written (sessions.skill_file_path)."""
    path: str = Field(min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_][A-Za-z0-9._/-]*$")
    content: str = Field(max_length=1024 * 1024)


class SkillSpec(BaseModel):
    """One of the person's ERI skills (SPEC §42.10), as brain-assist sends it."""
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")
    name: str = Field("", max_length=80)
    description: str = Field("", max_length=300)
    body: str = Field(min_length=1, max_length=40000)
    # §42.11: always (in the system prompt) | on_request (listed) | catalog (hidden)
    mode: str = Field("catalog", pattern=r"^(always|on_request|catalog)$")
    # §184: bundled text files (older brain-assist: none)
    files: List[SkillFile] = Field(default_factory=list, max_length=128, repr=False)


class CreateIn(BaseModel):
    id: Optional[str] = Field(None, pattern=r"^[0-9a-f]{32}$")
    owner: str = Field(min_length=1, max_length=64)
    actor: Optional[str] = Field(None, max_length=64)
    mode: Literal["worktree", "new", "direct", "clone"] = "worktree"
    path: Optional[str] = Field(None, max_length=300)
    slug: Optional[str] = Field(None, max_length=63)
    base: Optional[str] = Field(None, max_length=100)
    # empty = a session that waits for its first message (SPEC §28.5): the
    # workspace is prepared now, nothing runs until `/message`
    task: str = Field("", max_length=20000)
    model: str = Field(min_length=1, max_length=120)
    planner_model: Optional[str] = Field(None, max_length=120)
    models: List[ModelSpec] = Field(min_length=1, max_length=8)
    check: Optional[str] = Field(None, max_length=500)
    title: str = Field("", max_length=200)
    start: bool = True
    meta: Dict[str, Any] = Field(default_factory=dict)
    # P3: project context precomputed by brain-assist (past sessions, code
    # graph, lessons), prepended to the first prompt only; `context_info` =
    # what it contains, for the clients ({sessions, graph, lessons, doc})
    context: str = Field("", max_length=20000)
    context_info: Dict[str, Any] = Field(default_factory=dict)
    # the mode (SPEC §25.22); `plan_tasks` = Plan's «run the tasks one by one»;
    # `full_auto_approval` = the owner's phone approval of a Full-auto start;
    # `openspec_init` = the owner's consent to create openspec/ (Plan only)
    code_mode: Literal["", "classic", "plan", "semi_auto", "full_auto"] = ""
    plan_tasks: bool = False
    full_auto_approval: str = Field("", max_length=64)
    openspec_init: bool = False
    # the pre-#42 pair, mapped when `code_mode` is empty
    session_mode: Literal["", "classic", "plan", "task", "auto"] = ""
    permission_mode: Literal["", "ask", "auto", "plan", "bypass"] = ""
    # SPEC §28: `clone` mode = {name?, forge: {provider, api_url, git_url,
    # public_url, token, username, owner, repo}} (token for that one git
    # process, never stored); `fetch` = refresh origin before the worktree
    # (`fetch_forge` = the connection matching origin, optional); the code
    # graph id of the repo for the sandbox's graph_* tools
    clone: Optional[Dict[str, Any]] = Field(None, repr=False)
    fetch: bool = False
    fetch_forge: Optional[Dict[str, Any]] = Field(None, repr=False)
    graph_repo: str = Field("", max_length=100)
    default_branch: str = Field("", max_length=100)
    # SPEC §42.10: the person's enabled ERI skills, written hidden into the
    # agent dir (read on request); a snapshot taken at creation
    skills: List[SkillSpec] = Field(default_factory=list, max_length=500, repr=False)


@app.post("/sessions", dependencies=[Depends(_auth)])
async def create(req: CreateIn):
    if root_problem():
        raise HTTPException(503, {"code": "runner.root", "message": root_problem()})
    sess = await manager().create(
        req.owner, req.mode, req.task, req.model, [m.model_dump(exclude_none=True) for m in req.models],
        path=req.path, slug=req.slug, base=req.base, planner_model=req.planner_model,
        check=req.check, sid=req.id, title=req.title, start=req.start, meta=req.meta,
        context=req.context, context_info=req.context_info, session_mode=req.session_mode,
        openspec_init=req.openspec_init, clone=req.clone, fetch=req.fetch, fetch_forge=req.fetch_forge,
        graph_repo=req.graph_repo, default_branch=req.default_branch,
        skills=[s.model_dump() for s in req.skills], permission_mode=req.permission_mode, actor=req.actor,
        code_mode=req.code_mode, plan_tasks=req.plan_tasks, full_auto_approval=req.full_auto_approval)
    return sess.public()


@app.get("/sessions", dependencies=[Depends(_auth)])
async def list_sessions(owner: Optional[str] = None, limit: int = Query(50, ge=1, le=500)):
    rows = sorted(manager().sessions.values(), key=lambda s: s.updated, reverse=True)
    if owner:
        rows = [s for s in rows if s.owner == owner]
    return {"results": [s.public() for s in rows[:limit]]}


@app.get("/sessions/{sid}", dependencies=[Depends(_auth)])
async def get_session(sid: str):
    return manager().get(sid).public()


@app.get("/sessions/{sid}/events", dependencies=[Depends(_auth)])
async def events(sid: str, after: int = 0, wait: int = 1):
    m = manager()
    sess = m.get(sid)
    if not wait:
        return {"seq": sess.seq, "events": [m._fresh(sess, e) for e in sess.events if e["seq"] > after]}

    async def stream():
        last = after
        yield ": open\n\n"
        while True:
            evs = await m.wait_events(sess, last, timeout=15.0)
            if not evs:
                yield ": ping\n\n"
                continue
            for ev in evs:
                last = ev["seq"]
                yield f"id: {ev['seq']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    delivery: Literal["prompt", "steer", "follow_up"] = "prompt"
    # SPEC §28.5: the project context of a session created without a task,
    # computed by brain-assist for its FIRST message (ignored afterwards)
    context: str = Field("", max_length=20000)
    context_info: Dict[str, Any] = Field(default_factory=dict)
    # SPEC §25.18: the names of already-uploaded files (.uploads/) to attach
    attachments: List[str] = Field(default_factory=list, max_length=10)
    # SPEC §143: in a work space, the person sending it (they drive the
    # session now) and whether they are an owner/admin of the space
    driver: str = Field("", max_length=64)
    driver_manager: Optional[bool] = None
    # SPEC §372: the owner's context settings {condense_at, margin_local, margin_cloud}, refreshed at each message
    context_policy: Optional[Dict[str, float]] = None


@app.post("/sessions/{sid}/message", dependencies=[Depends(_auth)])
async def message(sid: str, req: MessageIn):
    return await manager().submit(sid, req.text, req.delivery, context=req.context,
                                  context_info=req.context_info, attachments=req.attachments,
                                  driver=req.driver, driver_manager=req.driver_manager,
                                  context_policy=req.context_policy)


class DirectExecIn(BaseModel):
    command: str = Field(min_length=1, max_length=20000)
    # The caller's own verdict of who is asking (SPEC §27.10): brain-assist's
    # Principal, re-checked against this session's `owner` by `direct_exec`
    # itself — this field is never taken on faith on its own.
    by: str = Field(min_length=1, max_length=64)


@app.post("/sessions/{sid}/direct-exec", dependencies=[Depends(_auth)])
async def direct_exec(sid: str, req: DirectExecIn):
    return await manager().direct_exec(sid, req.command, req.by)


# ── uploaded files (SPEC §25.18) ───────────────────────────────────────────


@app.post("/sessions/{sid}/files", dependencies=[Depends(_auth)])
async def upload_file(sid: str, request: Request):
    """Store one phone file in the session's workspace `.uploads/`.
    The raw bytes are the body; the file name comes in `X-File-Name`."""
    m = manager()
    m.get(sid)
    name = request.headers.get("x-file-name", "")
    data = await request.body()
    return m.store_file(sid, name, data)


@app.get("/sessions/{sid}/files/{name}", dependencies=[Depends(_auth)])
async def get_file(sid: str, name: str):
    """One uploaded file back (the phone renders the images in the chat)."""
    path = manager().file_path(sid, name)
    media = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media, filename=name)


# ── files the agent shared with the user (SPEC §137) ──────────────────────


@app.get("/sessions/{sid}/shared", dependencies=[Depends(_auth)])
async def shared_list(sid: str):
    """The files the agent handed to the user with share_file."""
    return {"files": manager().shared_files(sid)}


@app.get("/sessions/{sid}/shared/{fid}", dependencies=[Depends(_auth)])
async def shared_get(sid: str, fid: str):
    """One shared file, streamed from the runner's frozen copy."""
    path, e = manager().shared_file(sid, fid)
    return FileResponse(path, media_type=e["mime"], filename=e["name"],
                        headers={"X-Content-SHA256": e["sha256"], "X-Content-Type-Options": "nosniff"})


# ── read-only file browser (SPEC §147) ────────────────────────────────────


def _browse_file(root: str, rel: str, mode: str, hide_uploads: bool):
    """One file of a tree, streamed: a preview (capped at CODE_BROWSE_PREVIEW_KB,
    text as text/plain, safe images inline, a binary refused with 415) or a
    download (capped at CODE_BROWSE_MAX_MB, `attachment`)."""
    s = settings()
    preview = mode == "preview"
    cap = int(s.browse_preview_kb * 1024) if preview else int(s.browse_max_mb * 1024 ** 2)
    fd, st, name = browse.open_file(root, rel, cap, hide_uploads=hide_uploads)
    try:
        ctype = browse.preview_type(name, fd) if preview else browse.mime_of(name)
    except BaseException:
        os.close(fd)
        raise
    if ctype is None:
        os.close(fd)
        return _err(415, "browse.binary", "this file has no preview: download it")
    headers = {"Content-Length": str(st.st_size), "X-Content-Type-Options": "nosniff",
               "Content-Security-Policy": "sandbox; default-src 'none'",
               "Cache-Control": "private, no-store",
               "Content-Disposition": browse.disposition("inline" if preview else "attachment", name)}
    return StreamingResponse(browse.chunks(fd, st.st_size), media_type=ctype, headers=headers)


@app.get("/sessions/{sid}/browse", dependencies=[Depends(_auth)])
async def session_browse(sid: str, path: str = Query("", max_length=1000)):
    """One folder of the session's workspace."""
    root, hide = manager().browse_root(sid)
    return await asyncio.to_thread(browse.listing, root, path, hide_uploads=hide)


@app.get("/sessions/{sid}/browse/file", dependencies=[Depends(_auth)])
async def session_browse_file(sid: str, path: str = Query(..., min_length=1, max_length=1000),
                              mode: Literal["preview", "download"] = "download"):
    root, hide = manager().browse_root(sid)
    return _browse_file(root, path, mode, hide)


@app.get("/browse", dependencies=[Depends(_auth)])
async def folder_browse(folder: str = Query(..., min_length=1, max_length=300),
                        path: str = Query("", max_length=1000)):
    """One folder inside a project folder of the root (`folder` as the picker
    lists it; brain-assist checked the person may see that project)."""
    root = paths.resolve(folder)
    return await asyncio.to_thread(browse.listing, root, path, hide_uploads=True)


@app.get("/browse/file", dependencies=[Depends(_auth)])
async def folder_browse_file(folder: str = Query(..., min_length=1, max_length=300),
                             path: str = Query(..., min_length=1, max_length=1000),
                             mode: Literal["preview", "download"] = "download"):
    return _browse_file(paths.resolve(folder), path, mode, True)


@app.post("/sessions/{sid}/abort", dependencies=[Depends(_auth)])
async def abort(sid: str):
    return await manager().abort(sid)


@app.post("/sessions/{sid}/compact", dependencies=[Depends(_auth)])
async def compact(sid: str):
    return await manager().compact(sid)


class ApprovalIn(BaseModel):
    approved: bool
    reason: str = Field("", max_length=300)
    remember: bool = False
    by: str = Field("", max_length=100)
    # SPEC §171: the approval rate limit tripped; the session pauses its approvals this long
    retry_after_s: float = Field(0.0, ge=0, le=86400)


@app.post("/sessions/{sid}/approvals/{rid}", dependencies=[Depends(_auth)])
async def approval(sid: str, rid: str, req: ApprovalIn):
    ok = await manager().resolve_approval(sid, rid, req.approved, req.reason, req.remember, req.by,
                                          req.retry_after_s)
    if not ok:
        raise HTTPException(404, {"code": "approval.not_pending", "message": "no such pending request"})
    return {"ok": True}


@app.post("/sessions/{sid}/secrets/{rid}", dependencies=[Depends(_auth)])
async def secret_value(sid: str, rid: str, request: Request):
    """The person's card, forwarded by brain-assist: the value goes to the sealed store and the scrubber, never to the engine.
    The body is read by hand: a validation error would send the input back, value included."""
    raw = await request.body()
    try:
        d = json.loads(raw) if 0 < len(raw) <= 16384 else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise HTTPException(422, {"code": "secret.body", "message": "expected a JSON object"})
    value = d.get("value") if isinstance(d, dict) and isinstance(d.get("value"), str) else ""
    cancel = bool(isinstance(d, dict) and d.get("cancel") is True)
    ok, code = await manager().resolve_secret(sid, rid, value, cancel)
    value = ""
    if not ok:
        raise HTTPException(404 if code == "secret.not_pending" else 422, {"code": code, "message": "cannot save this secret"})
    return {"ok": True}


@app.get("/sessions/{sid}/pr", dependencies=[Depends(_auth)])
async def pr_status(sid: str):
    return await manager().pr_status(sid)


class MergeIn(BaseModel):
    method: str = Field("", pattern=r"^(|squash|merge|rebase)$")
    expected_sha: str = Field("", pattern=r"^[0-9a-f]{0,64}$")
    by: str = Field("", max_length=100)
    approval_id: str = Field("", max_length=100)


@app.post("/sessions/{sid}/merge", dependencies=[Depends(_auth)])
async def merge(sid: str, req: MergeIn):
    return await manager().merge(sid, req.method, req.expected_sha, req.by, req.approval_id)


class ExtendIn(BaseModel):
    by: str = Field("", max_length=100)


@app.post("/sessions/{sid}/extend", dependencies=[Depends(_auth)])
async def extend(sid: str, req: Optional[ExtendIn] = None):
    return await manager().extend(sid, (req.by if req else ""))


@app.get("/sessions/{sid}/diff", dependencies=[Depends(_auth)])
async def diff(sid: str):
    from . import workspace
    sess = manager().get(sid)
    if sess.status in ("discarded",):
        raise HTTPException(409, {"code": "session.state", "message": "session discarded"})
    return await asyncio.to_thread(workspace.diff, sess.ws)


@app.post("/sessions/{sid}/check", dependencies=[Depends(_auth)])
async def check(sid: str):
    m = manager()
    sess = m.get(sid)
    if not sess.check:
        raise HTTPException(422, {"code": "check.none", "message": "no check command for this session"})
    return await m.run_check(sess)


class ForgeIn(BaseModel):
    """A forge target with a token for this one call (never stored)."""
    provider: Literal["github", "forgejo"]
    api_url: str = Field(min_length=8, max_length=300, pattern=r"^https?://")
    git_url: str = Field(min_length=8, max_length=300, pattern=r"^https?://")
    public_url: str = Field("", max_length=300)
    token: str = Field(min_length=1, max_length=500, repr=False)
    username: str = Field("", max_length=100)
    owner: str = Field("", max_length=100)
    repo: str = Field("", max_length=100)
    private: bool = True


class FinishIn(BaseModel):
    action: Literal["keep", "discard", "pr", "publish"]
    message: str = Field("", max_length=2000)
    keep_worktree: bool = False
    pr_title: str = Field("", max_length=200)
    pr_body: str = Field("", max_length=6000)
    forge: Optional[ForgeIn] = None


@app.post("/sessions/{sid}/finish", dependencies=[Depends(_auth)])
async def finish(sid: str, req: FinishIn):
    return await manager().finish(sid, req.action, req.message, req.keep_worktree,
                                  req.pr_title, req.pr_body, req.forge.model_dump() if req.forge else None)


@app.get("/sessions/{sid}/plan", dependencies=[Depends(_auth)])
async def plan(sid: str):
    return await asyncio.to_thread(manager().plan_docs, sid)


class ReviewIn(BaseModel):
    action: Literal["approve", "revise", "reject"]
    feedback: str = Field("", max_length=6000)


@app.post("/sessions/{sid}/plan/review", dependencies=[Depends(_auth)])
async def plan_review(sid: str, req: ReviewIn):
    return await manager().review(sid, req.action, req.feedback)


@app.get("/sessions/{sid}/board", dependencies=[Depends(_auth)])
async def board(sid: str):
    return manager().board_get(sid)


@app.get("/sessions/{sid}/board/preview", dependencies=[Depends(_auth)])
async def board_preview(sid: str, card: str = Query(max_length=64), to: str = Query(max_length=120)):
    return manager().board_preview(sid, card, to)


class BoardOpsIn(BaseModel):
    rev: int = Field(ge=0)
    ops: List[Dict[str, Any]] = Field(min_length=1, max_length=20)


@app.post("/sessions/{sid}/board/ops", dependencies=[Depends(_auth)])
async def board_ops(sid: str, req: BoardOpsIn):
    try:
        return await manager().board_ops(sid, req.rev, req.ops)
    except BoardError as e:
        if e.code == "board.stale":
            return JSONResponse({"error": {"code": e.code, "message": e.message, "board": manager().board_get(sid)}},
                                status_code=409)
        raise


class ModeIn(BaseModel):
    code_mode: Optional[Literal["classic", "plan", "semi_auto", "full_auto"]] = None
    plan_tasks: Optional[bool] = None
    openspec_init: bool = False
    confirmed: bool = False
    approval_id: str = Field("", max_length=64)
    dry_run: bool = False
    by: str = Field("", max_length=64)
    # the older spelling (SPEC §25.16), mapped
    session_mode: Optional[Literal["classic", "plan", "task", "auto"]] = None


@app.post("/sessions/{sid}/mode", dependencies=[Depends(_auth)])
async def set_mode(sid: str, req: ModeIn):
    if req.code_mode is None:
        if req.session_mode is None:
            raise HTTPException(422, {"code": "mode.field", "message": "send code_mode"})
        return await manager().set_legacy_mode(sid, session_mode=req.session_mode,
                                               openspec_init=req.openspec_init, confirmed=req.confirmed)
    return await manager().set_mode(sid, req.code_mode, req.openspec_init, req.plan_tasks, req.confirmed,
                                    req.approval_id, req.dry_run, req.by)


class ModelIn(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    models: List[ModelSpec] = Field(min_length=1, max_length=8)
    planner_model: Optional[str] = Field(None, max_length=120)
    keep_planner: bool = True
    note: Dict[str, Any] = Field(default_factory=dict)
    context_policy: Optional[Dict[str, float]] = None      # SPEC §372


@app.post("/sessions/{sid}/model", dependencies=[Depends(_auth)])
async def set_model(sid: str, req: ModelIn):
    return await manager().set_model(sid, req.model, [m.model_dump(exclude_none=True) for m in req.models],
                                     planner_model=req.planner_model, keep_planner=req.keep_planner,
                                     note=req.note, context_policy=req.context_policy)


class AdvisorIn(BaseModel):
    enabled: bool
    model: Optional[ModelSpec] = None
    max_uses: int = Field(3, ge=1, le=10)


@app.post("/sessions/{sid}/advisor", dependencies=[Depends(_auth)])
async def set_advisor(sid: str, req: AdvisorIn):
    """SPEC §193: the advisor on/off for the session's next runs; `model` = the advisor's API model entry."""
    if req.enabled and req.model is None:
        raise HTTPException(422, "an advisor model is needed to turn the advisor on")
    adv = {"spec": req.model.model_dump(exclude_none=True), "max_uses": req.max_uses} if req.enabled else None
    return await manager().set_advisor(sid, adv)


class PermissionIn(BaseModel):
    permission_mode: Literal["ask", "auto", "plan", "bypass"]
    confirmed: bool = False


@app.post("/sessions/{sid}/permission", dependencies=[Depends(_auth)])
async def set_permission(sid: str, req: PermissionIn):
    return await manager().set_legacy_mode(sid, permission_mode=req.permission_mode, confirmed=req.confirmed)


class HostAccessIn(BaseModel):
    """SPEC §27.9. `enable`: brain-assist after the owner's phone approval
    (`approval_id` required); `dry_run`: only check that it may be asked."""
    enable: bool
    by: str = Field(min_length=1, max_length=64)
    approval_id: str = Field("", max_length=64)
    reason: str = Field("", max_length=500)
    dry_run: bool = False
    # SPEC §143: in a work space, whether `by` is an owner/admin of the space
    manager: Optional[bool] = None


class NetAccessIn(BaseModel):
    enable: bool = False
    by: str = Field("", max_length=100)


@app.post("/sessions/{sid}/net-access", dependencies=[Depends(_auth)])
async def net_access(sid: str, req: NetAccessIn):
    return await manager().net_access(sid, req.enable, req.by)


@app.post("/sessions/{sid}/host-access", dependencies=[Depends(_auth)])
async def host_access(sid: str, req: HostAccessIn):
    return await manager().host_access(sid, req.enable, req.by, req.approval_id, req.reason, req.dry_run,
                                       req.manager)


@app.delete("/sessions/{sid}", dependencies=[Depends(_auth)])
async def delete(sid: str):
    await manager().delete(sid)
    return {"deleted": True}


@app.get("/slots", dependencies=[Depends(_auth)])
async def slots():
    return manager().slot.state()


class SelftestIn(BaseModel):
    blocked: List[str] = Field(default_factory=lambda: ["https://example.com", "http://1.1.1.1"],
                               max_length=8)


@app.post("/selftest/egress", dependencies=[Depends(_auth)])
async def selftest(req: SelftestIn):
    s = settings()
    ok_posture = await sandbox.network_ok(s)
    tok = tokens.mint(s.egress_key, "selftest", [], 120)
    gw_tok = gateway.mint_token(s.gateway_key, "selftest", 120) if sandbox.gateway_on(s) and len(s.gateway_key) >= 32 else ""
    m = manager()
    m.selftest_running = True
    try:
        r = await sandbox.exec_cmd(sandbox.selftest_argv(s, tok, req.blocked,
                                                         expect_blocked=not s.full_access, gateway_token=gw_tok),
                                   timeout=90)
    finally:
        m.selftest_running = False
    try:
        res = json.loads(r["out"].strip().splitlines()[-1])
    except (ValueError, IndexError):
        res = {"error": (r["err"] or r["out"])[-400:]}
    if sandbox.gateway_on(s):
        # direct internet blocked, a tunnel to an allowlisted host opens, an unlisted host and a private address are refused
        net_ok = (all(str(res.get(u, "")).startswith("blocked") for u in req.blocked)
                  and " 200" in str(res.get("gw_allowed", ""))
                  and " 403" in str(res.get("gw_unlisted", "")) and " 403" in str(res.get("gw_private", "")))
    elif s.full_access:
        net_ok = all(str(res.get(u, "")).startswith("REACHABLE") for u in req.blocked)
    else:
        net_ok = all(str(res.get(u, "")).startswith("blocked") for u in req.blocked)
    ok = (ok_posture is True and res.get("egress") == 200 and net_ok)
    return {"ok": ok, "network_ok": ok_posture, "full_access": s.full_access, "gateway": sandbox.gateway_on(s),
            "results": res}


class EgressTokenIn(BaseModel):
    # `local-…` only: never the id of a runner session, whose activity and
    # registries/MCP claims a CLI token must not reach
    sid: str = Field(pattern=r"^local-[0-9a-f]{8,64}$")
    models: List[str] = Field(min_length=1, max_length=32)
    ttl_s: int = Field(900, ge=60, le=3600)


@app.post("/egress-tokens", dependencies=[Depends(_auth)])
async def egress_token(req: EgressTokenIn):
    """A short-lived egress token for the models of a local `eri` session
    (SPEC §93.5). No registry or MCP claim: the CLI gets the model and nothing
    else of the sandbox's network."""
    s = settings()
    if len(s.egress_key) < 32:
        raise HTTPException(503, {"code": "runner.egress_key", "message": "CODE_EGRESS_KEY not configured"})
    models = [m for m in req.models if m and len(m) <= 128]
    if not models:
        raise HTTPException(422, {"code": "runner.models", "message": "no model"})
    return {"token": tokens.mint(s.egress_key, req.sid, models, req.ttl_s), "expires_in": req.ttl_s}


@app.get("/egress/upstream-models", dependencies=[Depends(_auth)])
async def egress_upstream_models():
    """The LiteLLM models the egress proxy's key may call (brain-assist compares them with ERI Code's
    catalog). The runner holds the HMAC key, so it mints a one-minute token for the question."""
    s = settings()
    if len(s.egress_key) < 32:
        raise HTTPException(503, {"code": "runner.egress_key", "message": "CODE_EGRESS_KEY not configured"})
    base = s.egress_url[:-3] if s.egress_url.endswith("/v1") else s.egress_url
    tok = tokens.mint(s.egress_key, "upstream-models", [], 60)
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(f"{base}/upstream-models", headers={"Authorization": f"Bearer {tok}"})
    except httpx.HTTPError as e:
        raise HTTPException(502, {"code": "runner.egress", "message": type(e).__name__})
    if r.status_code != 200:
        raise HTTPException(502, {"code": "runner.egress", "message": f"egress answered {r.status_code}"})
    return {"models": list((r.json() or {}).get("models") or [])}


class PythonRunIn(BaseModel):
    code: str = Field(min_length=1, max_length=pyexec.MAX_CODE_CHARS)
    # the conversation the run belongs to (its scratch files); "" = none kept
    scope: str = Field("", max_length=300)
    inputs: List[Dict[str, Any]] = Field(default_factory=list, max_length=pyexec.MAX_INPUTS)
    timeout_s: Optional[float] = None


@app.post("/python/run", dependencies=[Depends(_auth)])
async def python_run(req: PythonRunIn):
    """SPEC §158: ERI Chat's `python` tool. No network, no host path writable."""
    try:
        job = pyexec.clean_job(req.model_dump())
        return await pyexec.pool().run(job, scope=req.scope)
    except pyexec.PyError as e:
        return _err(e.status, e.code, str(e))


class BridgeStartIn(BaseModel):
    code: str = Field(min_length=1, max_length=pyexec.MAX_CODE_CHARS)
    prelude: str = Field("", max_length=pybridge.MAX_PRELUDE)
    tools: List[str] = Field(default_factory=list, max_length=pybridge.MAX_TOOLS)
    timeout_s: Optional[float] = None
    max_calls: Optional[int] = None


class BridgeReplyIn(BaseModel):
    ok: bool = True
    text: str = Field("", max_length=200_000)


@app.post("/python/bridge/start", dependencies=[Depends(_auth)])
async def python_bridge_start(req: BridgeStartIn):
    """Code Mode (brain-assist SPEC §997): a program that asks brain-assist for read-only tool calls, step by step.
    Every connection is brain-assist's; `/python/run` is unchanged."""
    try:
        return await pybridge.start(req.model_dump())
    except pyexec.PyError as e:
        return _err(e.status, e.code, str(e))


@app.post("/python/bridge/{rid}/reply", dependencies=[Depends(_auth)])
async def python_bridge_reply(rid: str, req: BridgeReplyIn):
    try:
        return await pybridge.reply(rid, req.ok, req.text)
    except pyexec.PyError as e:
        return _err(e.status, e.code, str(e))


@app.post("/python/bridge/{rid}/abort", dependencies=[Depends(_auth)])
async def python_bridge_abort(rid: str):
    return await pybridge.abort(rid)


@app.get("/python/status", dependencies=[Depends(_auth)])
async def python_status():
    return pyexec.pool().status()


@app.get("/maintenance", dependencies=[Depends(_auth)])
async def maintenance(days: Optional[float] = Query(None, ge=0, le=3650)):
    s = settings()
    m = manager()
    return {"disk": await asyncio.to_thread(workspace.disk, s),
            "gc": {"days": s.gc_days, "enabled": s.gc_days > 0, "last_run": m.maint["last_gc"],
                   "last_result": m.maint["last_gc_result"]},
            "reconcile": {"last_run": m.maint["last_reconcile"], "orphans_killed": m.maint["orphans_killed"]},
            "stale": await asyncio.to_thread(m.stale, days)}


class GcIn(BaseModel):
    days: Optional[float] = Field(None, ge=0, le=3650)
    delete_branches: List[str] = Field(default_factory=list, max_length=200)
    dry_run: bool = False


@app.post("/maintenance/gc", dependencies=[Depends(_auth)])
async def gc(req: GcIn):
    return await manager().gc(req.days, req.delete_branches, req.dry_run)


@app.post("/maintenance/reconcile", dependencies=[Depends(_auth)])
async def reconcile():
    return {"killed": await manager().reconcile_orphans()}


# ── code maps (SPEC §181) ─────────────────────────────────────────────────────

class MapsJobIn(BaseModel):
    space_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    repo: str = Field(min_length=1, max_length=400)      # the project's folder, relative to the root
    tool: Literal["floorplan", "archify"] = "floorplan"
    requested_by: str = Field("", max_length=80)
    reason: str = Field("manual", max_length=40)
    model: str = Field("", max_length=160)                 # empty = CODE_MAPS_MODEL (local)
    context_window: int = Field(0, ge=0, le=2_000_000)
    cloud: bool = False
    language: str = Field("", max_length=8)               # SPEC §181 decision 9; empty = the project's last
    # SPEC §181.16: why a cloud run asked for runs on the local model (the project's budget)
    cloud_fallback: str = Field("", max_length=40, pattern=r"^[a-z0-9_.]*$")
    # P4 (SPEC §181.17): an Archify diagram on demand — the question, the type ('' = the agent's choice)
    question: str = Field("", max_length=600)
    diagram: str = Field("", max_length=20)


@app.post("/maps/jobs", dependencies=[Depends(_auth)])
async def maps_submit(req: MapsJobIn):
    try:
        return {"job": maps.queue().submit(req.space_id, req.project_id, req.repo, req.tool,
                                           req.requested_by, req.reason, req.model, req.context_window,
                                           req.cloud, req.language, req.cloud_fallback, req.question,
                                           req.diagram)}
    except maps.MapsError as e:
        return _err(e.status, e.code, str(e))


class MapsCloudIn(BaseModel):
    model: str = Field(min_length=1, max_length=160)
    context_window: int = Field(0, ge=0, le=2_000_000)


class MapsSettingsIn(BaseModel):
    initial_model: Optional[Literal["auto", "local"]] = None
    language: Optional[str] = Field(None, max_length=8)   # checked against maps.SETTINGS
    # P2 (SPEC §181.15): the automatic refresh, its model, the project's folder, who turned it on
    auto: Optional[bool] = None
    auto_model: Optional[Literal["local", "cloud"]] = None
    auto_repo: Optional[str] = Field(None, max_length=400)
    auto_by: Optional[str] = Field(None, max_length=80)
    auto_cloud: Optional[MapsCloudIn] = None
    clear_auto_cloud: bool = False
    diagram_model: Optional[Literal["local", "cloud"]] = None    # P4, SPEC §181.17


@app.put("/maps/{space_id}/{project_id}/settings", dependencies=[Depends(_auth)])
async def maps_settings(space_id: str, project_id: str, req: MapsSettingsIn):
    patch = req.model_dump(exclude_none=True, exclude={"clear_auto_cloud"})
    if req.clear_auto_cloud:
        patch["auto_cloud"] = None
    try:
        if patch.get("auto_repo"):
            maps.resolve_repo(patch["auto_repo"])          # a folder of the root, a git repository
        out = maps.write_settings(space_id, project_id, patch)
    except maps.MapsError as e:
        return _err(e.status, e.code, str(e))
    if out.get("auto"):
        maps_auto.nudge()
    return {"settings": out}


@app.get("/maps/{space_id}/{project_id}", dependencies=[Depends(_auth)])
async def maps_state(space_id: str, project_id: str, repo: str = Query("", max_length=400)):
    """The project's maps: the current/last job, the last successful run's
    meta, the recent history, and (with `repo`) the default branch's head and
    how many commits the map is behind."""
    try:
        q = maps.queue()
        st = maps.read_status(space_id, project_id)
        if st and st.get("state") == "queued":
            st["position"] = q.position(st.get("id") or "")
        meta = maps.read_meta(space_id, project_id)
        ast = maps.read_status(space_id, project_id, tool="archify")
        if ast and ast.get("state") == "queued":
            ast["position"] = q.position(ast.get("id") or "")
        out: Dict[str, Any] = {"status": st, "meta": meta, "history": maps.history(space_id, project_id, n=5),
                               # P4 (SPEC §181.17): the diagrams on demand and their current/last job
                               "archify_status": ast,
                               "diagrams": maps.maps_archify.diagrams(maps.store_dir(space_id, project_id)),
                               "archify_max": settings().maps_archify_max,
                               "enabled": settings().maps_enabled,
                               "settings": maps.read_settings(space_id, project_id),
                               "local_model": settings().maps_model,
                               "languages": list(maps.maps_lang.LANGUAGES),
                               "auto_state": maps_auto.public_state(maps_auto.read_state(space_id, project_id))}
        if repo:
            real = maps.resolve_repo(repo)
            if out["settings"].get("auto") and out["settings"].get("auto_repo") != repo:
                # the project's folder moved (brain-assist resolves it at every read)
                out["settings"] = maps.write_settings(space_id, project_id, {"auto_repo": repo})
            head = await asyncio.to_thread(maps.head_of, real)
            out["head"] = head
            if meta and meta.get("commit"):
                out["behind"] = await asyncio.to_thread(maps.behind, real, meta["commit"], head["commit"])
        return out
    except maps.MapsError as e:
        return _err(e.status, e.code, str(e))


@app.get("/maps/{space_id}/{project_id}/file", dependencies=[Depends(_auth)])
async def maps_file(space_id: str, project_id: str, path: str = Query(..., min_length=1, max_length=400)):
    try:
        real = maps.store_file(space_id, project_id, path)
    except maps.MapsError as e:
        return _err(e.status, e.code, str(e))
    ctype = mimetypes.guess_type(real)[0] or "application/octet-stream"
    return FileResponse(real, media_type=ctype, headers={"X-Content-Type-Options": "nosniff",
                                                         "Cache-Control": "private, no-store"})


@app.delete("/maps/{space_id}/{project_id}/archify/{slug}", dependencies=[Depends(_auth)])
async def maps_diagram_delete(space_id: str, project_id: str, slug: str):
    """P4: delete one diagram of the project (brain-assist checks who may)."""
    try:
        gone = maps.maps_archify.delete(maps.store_dir(space_id, project_id), slug)
    except maps.MapsError as e:
        return _err(e.status, e.code, str(e))
    except maps.maps_archify.ArchifyError as e:
        return _err(e.status, e.code, str(e))
    if not gone:
        return _err(404, "maps.not_found", "no such diagram")
    return {"deleted": slug}


def main() -> None:
    import os

    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("CODE_RUNNER_PORT", "8000")))


if __name__ == "__main__":
    main()
