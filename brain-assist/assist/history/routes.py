# SPDX-License-Identifier: MPL-2.0
"""Conversation history API, v1 (`/v1/history/*`). Contract: SPEC §16.

Every route works on the token's primary user (`Principal.user_id`) plus the
SHARED accounts it is a member of (SPEC §16.6): there is no `user_id`
parameter, and ids the caller cannot see answer 404. Members of a shared
account can read, continue, regenerate, rename and file its conversations;
pin/archive is per member; deleting needs `CHAT_HISTORY_SHARED_DELETE`.
Turns themselves are NOT sent here: they go through `POST /v1/assist` and the
WebSocket with `conversation_id`. This router reads, organises, regenerates
and exports.
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from ..project_folders import check_providers, normalize_folders
from . import move as chat_move
from . import service as svc
from .. import model_sampling, shared_folders, spaces, trash, work_folders

router = APIRouter(prefix="/v1/history")


def _space_scope(p: Principal) -> Optional[str]:
    """The work scope owning a work space's rows (#30: their folder sources are
    the person's), None in the personal space."""
    return p.user_id if getattr(p, "space", None) is not None else None

COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"
# a PATCH clears the icon / colour with "" (the clients drop nulls from the wire)
COLOR_OR_EMPTY = r"^(#[0-9a-fA-F]{6})?$"
SCOPE_PATTERN = "^(mine|shared|all)$"


def _categories(raw: Optional[List[str]]) -> Optional[List[str]]:
    """`category=chat&category=api` or `category=chat,api`; unknown -> 422."""
    if not raw:
        return None
    cats = [c.strip().lower() for item in raw for c in item.split(",") if c.strip()]
    bad = [c for c in cats if c not in svc.CATEGORIES and c != "voice"]
    if bad:
        raise ApiError(422, "history.category_invalid", f"unknown category: {', '.join(bad)}")
    return cats or None


def _agents_filter(raw: Optional[List[str]]) -> Optional[List[str]]:
    """`agent=<id>&agent=none` or `agent=<id>,none` (SPEC §432). `none` (or `eri`) = the assistant itself
    (a chat bound to no agent). Ids are matched as stored, never checked against the roster: an agent
    archived since still filters its old chats."""
    if not raw:
        return None
    out: List[str] = []
    for item in raw:
        for a in item.split(","):
            a = a.strip()
            if not a:
                continue
            if len(a) > 64:
                raise ApiError(422, "history.agent_invalid", "agent id too long")
            a = "none" if a.lower() in ("none", "eri") else a
            if a not in out:
                out.append(a)
    return out or None


async def _target_owner(owner: Optional[str], p: Principal) -> Tuple[str, svc.Access]:
    """Owner of something new: the caller, or a shared account it belongs to."""
    acc = await svc.access(p)
    o = (owner or "").strip().lower() or p.user_id
    if not acc.can_read(o):
        raise ApiError(403, "scope.denied", f"user '{o}' is not this profile nor one of its groups")
    return o, acc


def _forbid_delete(owner: str, acc: svc.Access) -> None:
    if not svc.can_delete(owner, acc):
        raise ApiError(403, "history.forbidden", "members of a shared account cannot delete this")


def _forbid_manage(conv: Dict[str, Any], acc: svc.Access) -> None:
    """SPEC §54.2: a work chat is rearranged (renamed, refiled, made private
    or shared, deleted) by its author or an owner/admin of the space."""
    if not svc.can_manage(conv, acc):
        raise ApiError(403, "history.forbidden", "only its author or a space admin can change this chat")


async def _brain_project(p: Principal, acc: svc.Access, brain_project_id: str) -> Dict[str, Any]:
    """A first-class project of the request's space that the person may reach
    (SPEC §54.3), asked to eri-brain-api as the person; 404 otherwise."""
    from .. import brain, spaces
    if not spaces.enabled():
        raise ApiError(404, "history.project_not_found", "project not found")
    sid = acc.space_id or f"{spaces.PERSONAL_PREFIX}{acc.viewer}"
    if acc.projects is not None and brain_project_id not in acc.projects:
        raise ApiError(404, "history.project_not_found", "project not found")
    try:
        projects = await brain.space_projects(sid, acc.viewer)
    except ApiError:
        projects = []
    hit = next((x for x in projects if x.get("id") == brain_project_id), None)
    if hit is None:
        raise ApiError(404, "history.project_not_found", "project not found")
    return hit


# ── capabilities and settings ───────────────────────────────────────────────

@router.get("")
async def info(p: Principal = Depends(require_principal)):
    c = svc.cfg()
    return {"api_version": svc.API_VERSION, "export_format": svc.EXPORT_FORMAT,
            "export_version": svc.EXPORT_VERSION,
            "retention_days": svc.retention_days(p.user_id),
            "auto_title": c["auto_title"], "whatsapp_split": c["wa_split"],
            "shared_folders": shared_folders.enabled()}


class SettingsIn(BaseModel):
    # null = back to the server default (CHAT_HISTORY_RETENTION_DAYS); 0 = forever
    retention_days: Optional[float] = Field(None, ge=0, le=36500)


@router.get("/settings")
async def get_settings(p: Principal = Depends(require_principal)):
    own = svc.store().get_settings(p.user_id)
    return {"retention_days": svc.retention_days(p.user_id),
            "retention_days_default": svc.cfg()["retention_days"],
            "retention_days_custom": own.get("retention_days")}


@router.put("/settings")
async def put_settings(req: SettingsIn, p: Principal = Depends(require_principal)):
    from .. import spaces
    if getattr(p, "space", None) is not None and not spaces.manager(p):
        # SPEC §54: the retention of a work space's chats is the space's
        raise ApiError(403, "history.forbidden", "only a space owner or admin can change this")
    svc.store().set_setting(p.user_id, "retention_days", req.retention_days)
    return await get_settings(p)


# ── projects ────────────────────────────────────────────────────────────────

class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    # the caller (default) or a shared account it belongs to
    owner: Optional[str] = Field(None, max_length=64)
    description: str = Field("", max_length=2000)
    instructions: str = Field("", max_length=svc.INSTR_CHARS)
    icon: Optional[str] = Field(None, max_length=32)
    color: Optional[str] = Field(None, pattern=COLOR_PATTERN)
    # SPEC §21: [{provider: "nextcloud", path: "/Work/ClientX"}]
    knowledge_folders: Optional[List[Any]] = Field(None, max_length=20)
    # agent new chats of the project start with (SPEC §17); null = plain assistant
    default_agent_id: Optional[str] = Field(None, max_length=64)
    # SPEC §54.3: the first-class project (eri-brain-api) this folder is the chat
    # folder of; required in a work space
    brain_project_id: Optional[str] = Field(None, max_length=64)


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=120)
    description: Optional[str] = Field(None, max_length=2000)
    instructions: Optional[str] = Field(None, max_length=svc.INSTR_CHARS)
    icon: Optional[str] = Field(None, max_length=32)
    color: Optional[str] = Field(None, pattern=COLOR_OR_EMPTY)
    archived: Optional[bool] = None
    # the caller's own pin (per user, not a property of the project)
    pinned: Optional[bool] = None
    knowledge_folders: Optional[List[Any]] = Field(None, max_length=20)
    default_agent_id: Optional[str] = Field(None, max_length=64)    # null/"" = none
    # SPEC §54.3: link a personal folder to a project of the personal space
    # ("" = unlink); a work folder stays its project's
    brain_project_id: Optional[str] = Field(None, max_length=64)
    # SPEC §842: the Style stop new chats of the project start at (-2..+2); null = none
    default_style: Optional[Any] = None


def _differs(key: str, value: Any, pr: Dict[str, Any]) -> bool:
    """Whether a PATCH value changes a managed field of the folder `pr`."""
    if key == "archived":
        return value is not None and bool(value) != bool(pr.get("archived"))
    if key == "knowledge_folders":
        return normalize_folders(value or []) != [f for f in (pr.get("knowledge_folders") or [])
                                                  if isinstance(f, dict)]
    if key == "name":
        return value is not None and value.strip() != (pr.get("name") or "")
    return (value or None) != (pr.get(key) or None)


def _project(pid: str, acc: svc.Access) -> Dict[str, Any]:
    pr = svc.store().get_project(pid)
    if pr is not None and pid in acc.shared_folders and acc.space_id is None:
        return pr                                  # SPEC §805: a folder shared with the person
    if (pr is None or not acc.can_read(pr["owner"])
            or (acc.shared(pr["owner"]) and (pr.get("kind") or "user") != "user")
            or not svc.folder_visible(pr, acc)):
        raise ApiError(404, "history.project_not_found", "project not found")
    return pr


def _owner_only(pr: Dict[str, Any], acc: svc.Access) -> None:
    """SPEC §805.3: a member reads and writes the chats; the folder is the owner's."""
    if pr["owner"] != acc.user_id and pr["id"] in acc.shared_folders:
        raise ApiError(403, "shared.owner_only", "only the owner of the folder can change it")


@router.get("/projects")
async def list_projects(archived: Optional[bool] = None,
                        scope: str = Query("all", pattern=SCOPE_PATTERN),
                        p: Principal = Depends(require_principal)):
    acc = await svc.access(p)
    await work_folders.sync_reach(acc)          # SPEC §98: every work project has its folder
    rows = svc.store().list_projects(acc.scoped(scope), archived, viewer=acc.user_id, vis=acc.vis())
    return {"results": [svc.public_project(r, acc) for r in rows]}


@router.post("/projects", status_code=201)
async def create_project(req: ProjectIn, p: Principal = Depends(require_principal)):
    if (req.brain_project_id or "").strip() and spaces.enabled():
        # SPEC §128: the Brain project names its space; no X-Brain-Space needed
        from .. import project_spaces
        p = await project_spaces.narrow_for_project(p, req.brain_project_id)
    owner, acc = await _target_owner(req.owner, p)
    folders = normalize_folders(req.knowledge_folders) if req.knowledge_folders else []
    check_providers(folders, owner, spaces.person(p), space_scope=_space_scope(p))
    agent_id = _agent_meta(req.default_agent_id, acc)     # 404 before anything is created
    bpid = (req.brain_project_id or "").strip() or None
    if acc.space_id is not None and not bpid:
        # SPEC §54.3: every work chat lives in a project; its folder is the
        # project's chat folder
        raise ApiError(422, "history.project_required",
                       "in a work space a chat folder belongs to a project (brain_project_id)")
    if bpid:
        if owner != acc.user_id or (acc.space_id is None and owner != acc.viewer):
            raise ApiError(403, "scope.denied", "a shared account's folder cannot be linked")
        await _brain_project(p, acc, bpid)
        if svc.store().project_for_brain(owner, bpid) is not None:
            raise ApiError(409, "history.project_exists", "this project already has a chat folder")
    pr = svc.store().create_project(owner, req.name.strip(), req.description, req.instructions,
                                    req.icon, req.color, space_id=acc.space_id,
                                    brain_project_id=bpid)
    if folders:
        svc.store().update_project(pr["id"], {"knowledge_folders": folders})
        pr = svc.store().get_project(pr["id"])
    if agent_id:
        svc.store().update_project(pr["id"], {"default_agent_id": agent_id})
        pr = svc.store().get_project(pr["id"]) or pr
    return svc.public_project(pr, acc)


@router.get("/projects/{pid}")
async def get_project(pid: str, p: Principal = Depends(require_principal)):
    acc = await svc.access(p)
    return svc.public_project(_project(pid, acc), acc)


@router.patch("/projects/{pid}")
async def patch_project(pid: str, req: ProjectPatch, p: Principal = Depends(require_principal)):
    acc = await svc.access(p)
    pr = _project(pid, acc)
    _owner_only(pr, acc)
    fields = req.model_dump(exclude_unset=True)
    shared_folders.refuse_on_shared(pr, fields)
    if work_folders.managed(pr):
        # SPEC §98: name, colour, archive and folders are the ERI Work project's;
        # a client re-sending the current value (a whole form) is not a change
        changed = [k for k in work_folders.MANAGED_FIELDS if k in fields and
                   _differs(k, fields[k], pr)]
        if changed:
            raise ApiError(403, "history.project_managed",
                           "this chat folder follows its project: change it there")
        for k in work_folders.MANAGED_FIELDS:
            fields.pop(k, None)
    if (pr.get("kind") or "user") != "user" and "instructions" in fields:
        raise ApiError(409, "history.system_project", "system projects have no instructions")
    if "pinned" in fields:
        pin = fields.pop("pinned")
        if pin is not None:
            svc.store().set_project_pinned(pid, acc.viewer, bool(pin))
    if "brain_project_id" in fields:
        bpid = (fields.pop("brain_project_id") or "").strip()
        if acc.space_id is not None:
            raise ApiError(409, "history.project_link_fixed",
                           "a work folder stays the chat folder of its project")
        if pr["owner"] != acc.viewer:
            raise ApiError(403, "scope.denied", "a shared account's folder cannot be linked")
        if bpid:
            await _brain_project(p, acc, bpid)
            other = svc.store().project_for_brain(pr["owner"], bpid)
            if other is not None and other["id"] != pid:
                raise ApiError(409, "history.project_exists", "this project already has a chat folder")
        svc.store().update_project(pid, {"brain_project_id": bpid or None})
    if "knowledge_folders" in fields:
        if (pr.get("kind") or "user") != "user":
            raise ApiError(409, "history.system_project", "system projects have no folders")
        fields["knowledge_folders"] = normalize_folders(fields["knowledge_folders"] or [])
        check_providers(fields["knowledge_folders"], pr["owner"], spaces.person(p),
                        pr.get("knowledge_folders"), space_scope=_space_scope(p))
    for k in ("icon", "color"):
        if k in fields:
            fields[k] = (fields[k] or "").strip() or None
    if "archived" in fields:
        fields["archived"] = 1 if fields["archived"] else 0
    if "name" in fields and fields["name"] is not None:
        fields["name"] = fields["name"].strip()
    if "default_agent_id" in fields:
        fields["default_agent_id"] = _agent_meta(fields["default_agent_id"], acc)
    if "default_style" in fields:
        fields["default_style"] = None if fields["default_style"] in (None, "") else model_sampling.stop(fields["default_style"])
    svc.store().update_project(pid, {k: v for k, v in fields.items() if v is not None or k in
                                     ("icon", "color", "default_agent_id", "default_style")})
    return svc.public_project(_project(pid, acc), acc)


@router.delete("/projects/{pid}")
async def delete_project(pid: str, delete_conversations: bool = False,
                         p: Principal = Depends(require_principal)):
    acc = await svc.access(p)
    pr = _project(pid, acc)
    _owner_only(pr, acc)
    _forbid_delete(pr["owner"], acc)        # a work folder: owners/admins of the space
    if work_folders.managed(pr):
        raise ApiError(403, "history.project_managed",
                       "this chat folder follows its project: archive or delete the project")
    if (pr.get("kind") or "user") != "user":
        raise ApiError(409, "history.system_project", "system projects cannot be deleted")
    # SPEC §74: its chats go to the trash (unfiled when restored)
    n = 0
    if delete_conversations:
        for r in svc.store().execute("SELECT id FROM conversations WHERE project_id=? "
                                     "AND deleted_at IS NULL", (pid,)):
            if svc.store().trash_conversation(r["id"], acc.viewer) is not None:
                _after_trash(r["id"])
                n += 1
    shared_folders.on_folder_delete(pr, acc.user_id)     # SPEC §805.4: members keep their own chats
    svc.store().delete_project(pid, False)
    return {"deleted": pid, "conversations_deleted": n, "conversations_trashed": n}


# ── conversations ───────────────────────────────────────────────────────────

class ConversationIn(BaseModel):
    title: str = Field("", max_length=200)
    # the caller (default) or a shared account it belongs to; a conversation
    # created in a shared account's project belongs to that account
    owner: Optional[str] = Field(None, max_length=64)
    project_id: Optional[str] = Field(None, max_length=64)
    model: Optional[str] = Field(None, max_length=64)
    # custom agent the conversation is bound to (SPEC §17)
    agent_id: Optional[str] = Field(None, max_length=64)
    # folders linked to this conversation only (SPEC §21.11)
    knowledge_folders: Optional[List[Any]] = Field(None, max_length=20)
    # SPEC §54.2, work spaces only: `project` (default in a project: every
    # member of the project reads and continues it) or `private` (its author)
    visibility: Optional[str] = Field(None, pattern="^(private|project)$")
    # SPEC §842: the Style stop (-2..+2) the chat starts at; absent = the project's default
    style: Optional[Any] = None


class ConversationPatch(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=200)
    project_id: Optional[str] = Field(None, max_length=64)    # null = no project
    pinned: Optional[bool] = None
    archived: Optional[bool] = None
    model: Optional[str] = Field(None, max_length=64)
    agent_id: Optional[str] = Field(None, max_length=64)    # null = plain ERI (SPEC §17)
    knowledge_folders: Optional[List[Any]] = Field(None, max_length=20)   # [] = unlink all
    visibility: Optional[str] = Field(None, pattern="^(private|project)$")   # work chats only
    # SPEC §842: this chat's Style stop (-2..+2); null = back to the project's default
    style: Optional[Any] = None


def _agent_meta(agent_id: Optional[str], acc: svc.Access) -> Optional[str]:
    """A usable agent id (404 otherwise), or None for "no agent"."""
    if not agent_id or agent_id.strip().lower() in ("none", "default"):
        return None
    from ..agents import service as agents
    return agents.usable(agent_id.strip(), acc)["id"]


def _project_agent(project_id: str, acc: svc.Access) -> Optional[str]:
    """The project's default agent, if it is still usable (deleted or no
    longer shared = no agent, never an error)."""
    pr = svc.store().get_project(project_id) or {}
    try:
        return _agent_meta(pr.get("default_agent_id"), acc)
    except ApiError:
        return None


def _check_project_target(project_id: Optional[str], owner: str, acc: svc.Access) -> None:
    """A conversation can only be filed in a project of its own owner."""
    if project_id:
        pr = _project(project_id, acc)
        if pr["owner"] != owner:
            raise ApiError(404, "history.project_not_found", "project not found")
        if (pr.get("kind") or "user") != "user":
            raise ApiError(409, "history.system_project", "conversations cannot be moved here")


@router.get("/conversations")
async def list_conversations(
        project_id: Optional[str] = Query(None, description="project id, or 'none' for unfiled"),
        pinned: Optional[bool] = None, archived: Optional[bool] = False,
        channel: Optional[str] = Query(None, max_length=16),
        category: Optional[List[str]] = Query(None, description="chat|assistant|whatsapp|secretary|api, "
                                                                 "repeatable or comma-separated"),
        scope: str = Query("all", pattern=SCOPE_PATTERN),
        q: Optional[str] = Query(None, max_length=200),
        before: Optional[float] = None, limit: int = Query(50, ge=1, le=200),
        agent: Optional[List[str]] = Query(None, description="agent id, or 'none' for the assistant "
                                                              "itself; repeatable or comma-separated"),
        p: Principal = Depends(require_principal)):
    st = svc.store()
    acc = await svc.access(p)
    owners = acc.scoped(scope)
    cats = _categories(category)
    agents_ = _agents_filter(agent)
    no_project = project_id == "none"
    pid = None if no_project else project_id
    vis = acc.vis()
    if q and q.strip():
        hits = svc.search(owners, q, limit=limit * 4)
        rows = {r["id"]: r for r in st.list_conversations(
            owners, pid, no_project, pinned, archived, channel, before, limit * 4,
            ids=[h["conversation_id"] for h in hits], viewer=acc.viewer, categories=cats, vis=vis,
            agents=agents_)}
        svc.attach_seen(list(rows.values()), acc)
        out = []
        for h in hits:
            r = rows.get(h["conversation_id"])
            if r is None:
                continue
            out.append({**svc.public_conversation(r, acc), "match": {
                "message_id": h["message_id"], "snippet": svc.safe_snippet(h["snippet"]),
                "title": bool(h.get("title_match"))}})
            if len(out) >= limit:
                break
        return {"results": out, "next_before": None}
    rows = st.list_conversations(owners, pid, no_project, pinned, archived, channel, before,
                                 limit + 1, viewer=acc.viewer, categories=cats, vis=vis,
                                 agents=agents_)
    more = len(rows) > limit
    rows = svc.attach_seen(rows[:limit], acc)
    return {"results": [svc.public_conversation(r, acc) for r in rows],
            "next_before": rows[-1]["updated_at"] if more and rows else None}


@router.get("/categories")
async def categories(scope: str = Query("all", pattern=SCOPE_PATTERN),
                     archived: Optional[bool] = False, p: Principal = Depends(require_principal)):
    """Per-category counts for the UI tabs (same visibility as the list)."""
    acc = await svc.access(p)
    counts = svc.store().category_counts(acc.scoped(scope), viewer=acc.viewer, archived=archived,
                                         vis=acc.vis())
    return {"counts": {k: v["count"] for k, v in counts.items()},
            "last_updated_at": {k: v["last_updated_at"] for k, v in counts.items()}}


@router.post("/conversations", status_code=201)
async def create_conversation(req: ConversationIn, p: Principal = Depends(require_principal)):
    """An empty conversation (e.g. "new chat in project X"): the first turn
    then goes to `POST /v1/assist` or the WebSocket with its `conversation_id`.
    In a shared account's project (or with `owner`) it belongs to that account.
    A work project's chat folder names its space (SPEC §128)."""
    if req.project_id:
        folder = svc.store().get_project(req.project_id) or {}
        p = await spaces.narrow_to(p, folder.get("space_id"))
    acc0 = await svc.access(p)
    if req.project_id and not req.owner and req.project_id in acc0.shared_folders:
        # SPEC §805.4: a member starts a chat in a folder shared with them
        owner, acc = svc.store().get_project(req.project_id)["owner"], acc0
        if acc0.shared_folders[req.project_id] != "writer":
            raise ApiError(403, "shared.read_only_role", "you can read this folder but not write in it")
    else:
        owner, acc = await _target_owner(req.owner, p)
        if req.project_id and not req.owner:
            owner = _project(req.project_id, acc)["owner"]
    _check_project_target(req.project_id, owner, acc)
    work: Dict[str, Any] = {}
    if acc.space_id is not None:
        # SPEC §54.2: the author is the person; a project chat is shared with
        # the project by default, a chat with no project is the author's
        if acc.projects is not None and not req.project_id:
            raise ApiError(403, "space.project_required", "start the chat inside one of your projects")
        work = {"space_id": acc.space_id, "author": acc.viewer,
                "visibility": req.visibility or ("project" if req.project_id else "private")}
    elif req.visibility:
        raise ApiError(422, "history.visibility_work_only", "visibility applies to work-space chats")
    folders = normalize_folders(req.knowledge_folders) if req.knowledge_folders else []
    check_providers(folders, owner, spaces.person(p), space_scope=_space_scope(p))
    in_shared = bool(req.project_id) and shared_folders.is_shared(req.project_id)
    if in_shared:
        if folders or req.agent_id:
            raise ApiError(409, "shared.folder_has_sources",
                           "a chat in a shared folder has no document folders or personal agent")
        agent_id = None
    else:
        agent_id = _agent_meta(req.agent_id, acc)
        if req.project_id and "agent_id" not in req.model_fields_set:
            agent_id = _project_agent(req.project_id, acc)
    conv = svc.store().create_conversation(
        owner, "app", title=req.title.strip(), title_source="user" if req.title.strip() else "none",
        project_id=req.project_id, model=req.model,
        meta={**({"agent_id": agent_id} if agent_id else {}),
              **({"style": model_sampling.stop(req.style)} if req.style not in (None, "") else {})} or None, **work)
    if in_shared:
        conv = shared_folders.stamp_new_chat(conv, acc.user_id)
    if folders:
        svc.store().update_conversation(conv["id"], {"knowledge_folders": folders})
        conv = svc.store().get_conversation(conv["id"]) or conv
    return svc.public_conversation(conv, acc)


@router.get("/conversations/{cid}")
async def get_conversation(cid: str, before_seq: Optional[int] = None,
                           limit: int = Query(50, ge=1, le=500),
                           p: Principal = Depends(require_principal)):
    conv, acc = await svc.readable(cid, p)
    svc.attach_seen([conv], acc)
    return {"conversation": svc.public_conversation(conv, acc),
            **svc.branch_page(conv, before_seq, limit),
            # SPEC §34: context usage, for the ring shown when a chat is reopened
            "context": await svc.context_info(conv)}


class SeenBody(BaseModel):
    ts: float = Field(..., ge=0, description="epoch seconds the person looked at the conversation")


@router.post("/conversations/{cid}/seen")
async def mark_seen(cid: str, req: SeenBody, p: Principal = Depends(require_principal)):
    """SPEC §16.10: the person's read cursor, shared by all their devices. Idempotent and monotonic
    (an older `ts` changes nothing); whoever can read the conversation moves their OWN cursor."""
    conv, acc = await svc.readable(cid, p)
    return {"conversation_id": cid, "seen_at": svc.mark_seen(conv, acc, req.ts)}


@router.get("/conversations/{cid}/context")
async def get_context(cid: str, summary: bool = False,
                      p: Principal = Depends(require_principal)):
    """Context usage of the conversation (SPEC §34.4); `summary=true` adds the
    condensed summary text (readable by whoever can read the conversation)."""
    conv, _ = await svc.readable(cid, p)
    return await svc.context_info(conv, with_summary=summary)


@router.post("/conversations/{cid}/condense")
async def condense(cid: str, p: Principal = Depends(require_principal)):
    """«Condensa ora» (SPEC §34.2): the older turns of the active branch become
    the conversation's summary now, the last `CONTEXT_KEEP_TURNS` stay."""
    from .. import turns
    conv, _ = await svc.readable(cid, p, write=True)
    if conv["read_only"]:
        raise ApiError(409, "history.read_only", "this conversation is read-only")
    run = turns.running(cid)
    if run is not None and not getattr(run, "finished", False):
        raise ApiError(409, "context.busy", "a turn of this conversation is running")
    res = await svc.condense_now(conv)
    conv, _ = await svc.readable(cid, p, write=True)
    return {**res, "context": await svc.context_info(conv)}


@router.get("/conversations/{cid}/turn")
async def get_turn(cid: str, p: Principal = Depends(require_principal)):
    """Lifecycle of the conversation's last turn (SPEC §16.8): `streaming`
    (with the text so far: re-attach over the WebSocket with `attach`),
    `done`, `error` or `none`."""
    from .. import spaces, turns
    if not turns.owned_by(cid, p.user_id, spaces.person(p)):   # a new chat still on its first turn
        await svc.readable(cid, p)
    out = turns.state(cid)
    out.pop("type", None)
    # SPEC §153.1: what a chat on screen polls — the newest message's seq
    # (anything above what it shows = reload) and the background work still
    # to deliver here (0 = no need to keep polling)
    from .. import bgtasks
    out["last_seq"] = svc.store().max_seq(cid)
    out["bg_pending"] = bgtasks.pending_in(cid)
    return out


@router.get("/conversations/{cid}/messages")
async def get_messages(cid: str, before_seq: Optional[int] = None,
                       limit: int = Query(50, ge=1, le=500),
                       p: Principal = Depends(require_principal)):
    conv, _ = await svc.readable(cid, p)
    return svc.branch_page(conv, before_seq, limit)


@router.patch("/conversations/{cid}")
async def patch_conversation(cid: str, req: ConversationPatch,
                             p: Principal = Depends(require_principal)):
    conv, acc = await svc.readable(cid, p)
    shared = acc.per_member(conv["owner"])
    fields = req.model_dump(exclude_unset=True)
    upd: Dict[str, Any] = {}
    mine: Dict[str, Any] = {}
    in_folder = bool(conv.get("project_id")) and shared_folders.narrowed(conv) is not None
    if in_folder and set(fields) - {"pinned", "archived"}:
        shared_folders.ensure_write(conv, acc.user_id)        # a viewer only pins/archives for themselves
        if fields.get("knowledge_folders") or fields.get("agent_id"):
            raise ApiError(409, "shared.folder_has_sources",
                           "a chat in a shared folder has no document folders or personal agent")
        if "project_id" in fields and conv["owner"] != acc.user_id:
            raise ApiError(403, "shared.owner_only", "only the owner of the folder moves its chats")
    if ("project_id" in fields and fields["project_id"] and not in_folder
            and shared_folders.is_shared(fields["project_id"])):
        raise ApiError(409, "shared.move_in_refused",
                       "an existing chat cannot be moved into a shared folder: start a new chat there")
    if set(fields) & {"title", "project_id", "knowledge_folders", "agent_id", "visibility"}:
        _forbid_manage(conv, acc)
    if "visibility" in fields:
        if not conv.get("space_id"):
            raise ApiError(422, "history.visibility_work_only", "visibility applies to work-space chats")
        if fields["visibility"]:
            upd["visibility"] = fields["visibility"]
    if acc.projects is not None and "project_id" in fields and not fields["project_id"]:
        raise ApiError(403, "space.project_required", "your chats stay inside your projects")
    if "title" in fields and fields["title"]:
        upd.update(title=fields["title"].strip(), title_source="user")
    dest = None
    if "project_id" in fields:
        if conv["read_only"]:
            raise ApiError(409, "history.read_only", "read-only conversations stay in their project")
        # a project of ANOTHER space moves the chat there (and «No project» takes a moved chat back
        # to where it came from); anything else is an ordinary refile inside the chat's own space
        dest = await chat_move.resolve(conv, acc, fields["project_id"])
        if dest is None:
            _check_project_target(fields["project_id"], conv["owner"], acc)
            upd["project_id"] = fields["project_id"] or None
    if "knowledge_folders" in fields:
        # SPEC §21.11: same rules as a project's folders, in the conversation owner's account
        if conv["read_only"]:
            raise ApiError(409, "history.read_only", "read-only conversations have no folders")
        upd["knowledge_folders"] = normalize_folders(fields["knowledge_folders"] or [])
        check_providers(upd["knowledge_folders"], conv["owner"], spaces.person(p),
                        conv.get("knowledge_folders"), space_scope=_space_scope(p))
    for k in ("pinned", "archived"):
        if fields.get(k) is not None:
            # a member's pin/archive is its own; the owner's is on the row
            (mine if shared else upd)[k] = 1 if fields[k] else 0
    if fields.get("model"):
        upd["model"] = fields["model"]
    if "style" in fields:
        meta = dict(upd.get("meta") or conv.get("meta") or {})
        if fields["style"] in (None, ""):
            meta.pop("style", None)
        else:
            meta["style"] = model_sampling.stop(fields["style"])
        upd["meta"] = meta
    if "agent_id" in fields:
        meta = dict(upd.get("meta") or conv.get("meta") or {})
        aid = _agent_meta(fields["agent_id"], acc)
        if aid:
            meta["agent_id"] = aid
        else:
            meta.pop("agent_id", None)
        upd["meta"] = meta
    svc.store().update_conversation(cid, upd)
    if mine:
        svc.store().set_user_state(cid, acc.viewer, mine)
    if "archived" in mine or "archived" in upd:
        # a WhatsApp chat archived here is archived on the phone too (and the other way round: wa_archive)
        from .. import wa_archive
        await wa_archive.to_whatsapp(conv, bool((mine if shared else upd)["archived"]))
    if dest is not None:
        conv, _ = await svc.readable(cid, p)
        return await chat_move.move(conv, acc, dest)
    conv, acc = await svc.readable(cid, p)
    if chat_move.origin_of(conv) is not None:      # a moved chat: heal a move that stopped half way
        chat_move.sync_satellites(cid, conv["owner"], conv.get("space_id") or None)
    return svc.public_conversation(conv, acc)


def _after_trash(cid: str) -> None:
    """What stops with a chat that goes to the trash (SPEC §74): its timers
    (§33) and follow-ups (§48) — they would fire into a chat nobody sees — and
    the sessions bound to it. Its artifacts stay (hidden) until the purge."""
    try:
        from ..timers import store as timer_store
        timer_store().delete_conversation(cid)
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..followups import store as followup_store
        followup_store().delete_conversation(cid)
    except Exception:  # noqa: BLE001
        pass
    try:
        from ..agents import consult_sessions
        consult_sessions.drop_conversation(cid)       # SPEC §154.12: open specialist sessions end with the chat
    except Exception:  # noqa: BLE001
        pass
    from .. import orchestrator
    for s in orchestrator.SESSIONS.values():
        if getattr(s, "conversation_id", None) == cid:
            s.conversation_id, s.conversation_new, s.history = None, False, []


@router.delete("/conversations/{cid}")
async def delete_conversation(cid: str, p: Principal = Depends(require_principal)):
    """SPEC §74: into the trash for TRASH_RETENTION_DAYS, then gone for good."""
    conv, acc = await svc.readable(cid, p)
    fr = svc._folder_chat_rule(conv, acc)
    if fr is not None:
        if not fr:
            raise ApiError(403, "history.forbidden", "only its author or the folder owner can delete this chat")
    elif acc.space_id is not None:
        _forbid_manage(conv, acc)
    else:
        _forbid_delete(conv["owner"], acc)
    at = svc.store().trash_conversation(cid, acc.viewer)
    if at is None:
        raise ApiError(404, "history.not_found", "conversation not found")
    _after_trash(cid)
    return {"deleted": cid, "trashed": True, "deleted_at": at, "purge_after": trash.purge_after(at)}


# ── the trash (SPEC §74) ────────────────────────────────────────────────────

def _trash_item(r: Dict[str, Any], acc: svc.Access) -> Dict[str, Any]:
    return {**svc.public_conversation(r, acc), "deleted_at": r.get("deleted_at"),
            "deleted_by": r.get("deleted_by"), "purge_after": trash.purge_after(r.get("deleted_at"))}


async def _trashed(cid: str, p: Principal) -> Tuple[Dict[str, Any], svc.Access]:
    """A trashed chat the caller may restore or delete forever; 404 otherwise
    (never 403: nobody learns that someone else's chat is in the trash)."""
    acc = await svc.access(p)
    conv = svc.store().trashed_conversation(cid)
    if conv is None or not svc.can_trash(conv, acc):
        raise ApiError(404, "history.not_found", "not in the trash")
    return conv, acc


@router.get("/trash")
async def list_trash(scope: str = Query("all", pattern=SCOPE_PATTERN),
                     limit: int = Query(200, ge=1, le=500), p: Principal = Depends(require_principal)):
    """The chats in the caller's trash: those they may restore, newest deletion first."""
    acc = await svc.access(p)
    rows = svc.store().list_trash(acc.scoped(scope), viewer=acc.viewer, vis=acc.vis(), limit=limit)
    return {"retention_days": trash.retention_days(),
            "results": [_trash_item(r, acc) for r in rows if svc.can_trash(r, acc)]}


@router.post("/trash/{cid}/restore")
async def restore_conversation(cid: str, p: Principal = Depends(require_principal)):
    conv, acc = await _trashed(cid, p)
    if not svc.store().restore_conversation(conv["id"]):
        raise ApiError(404, "history.not_found", "not in the trash")
    conv, acc = await svc.readable(cid, p)
    return svc.public_conversation(conv, acc)


def _purge(cid: str) -> bool:
    if not svc.store().purge_conversation(cid):
        return False
    from ..artifacts.routes import delete_for_conversation
    delete_for_conversation(cid)          # SPEC §18: artifacts go with their conversation
    return True


@router.delete("/trash/{cid}")
async def purge_conversation(cid: str, p: Principal = Depends(require_principal)):
    """Delete forever: messages, attachments, artifacts."""
    conv, _acc = await _trashed(cid, p)
    if not _purge(conv["id"]):
        raise ApiError(404, "history.not_found", "not in the trash")
    return {"purged": cid}


@router.delete("/trash")
async def empty_trash(scope: str = Query("all", pattern=SCOPE_PATTERN),
                      p: Principal = Depends(require_principal)):
    """«Svuota cestino»: every chat in the trash the caller may delete forever
    (in this space; a shared account's only with the delete right)."""
    acc = await svc.access(p)
    rows = svc.store().list_trash(acc.scoped(scope), viewer=acc.viewer, vis=acc.vis(), limit=100_000)
    n = sum(1 for r in rows if svc.can_trash(r, acc) and _purge(r["id"]))
    return {"purged": n}


class PromoteIn(BaseModel):
    # the turn to promote (a question or its answer); default: the last one
    message_id: Optional[str] = Field(None, max_length=64)
    # promote several consecutive turns of the active branch, up to this one
    through_message_id: Optional[str] = Field(None, max_length=64)


@router.post("/conversations/{cid}/promote", status_code=201)
async def promote(cid: str, req: Optional[PromoteIn] = None,
                  p: Principal = Depends(require_principal)):
    """Quick request(s) -> a real `chat` conversation: the messages are MOVED
    (not copied) out of the daily assistant/API conversation."""
    conv, acc = await svc.readable(cid, p, write=True)
    req = req or PromoteIn()
    new = svc.promote(conv, req.message_id, req.through_message_id)
    _forget_sessions(cid, p)
    return {"conversation": svc.public_conversation(svc.view(new, acc), acc),
            "source": svc.public_conversation(svc.view(svc.store().get_conversation(cid), acc), acc),
            **svc.branch_page(new, None, 50)}


class BranchIn(BaseModel):
    message_id: str = Field(min_length=1, max_length=64)


@router.post("/conversations/{cid}/branch")
async def switch_branch(cid: str, req: BranchIn, p: Principal = Depends(require_principal)):
    """Make the branch through `message_id` the active one (its latest leaf)."""
    conv, acc = await svc.readable(cid, p, write=True)
    m = svc.store().get_message(req.message_id)
    if m is None or m["conversation_id"] != conv["id"]:
        raise ApiError(404, "history.message_not_found", "message not found")
    svc.store().update_conversation(cid, {"current_leaf_id": svc.latest_leaf(cid, m["id"])})
    _forget_sessions(cid, p)
    conv, acc = await svc.readable(cid, p, write=True)
    return {"conversation": svc.public_conversation(conv, acc), **svc.branch_page(conv, None, 50)}


class OfflineMessageIn(BaseModel):
    # client-side id: the same message sent twice (a retried sync) is stored once
    client_id: str = Field(min_length=1, max_length=64)
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=100_000)
    created_at: Optional[float] = None
    model: Optional[str] = Field(None, max_length=64)


class OfflineTurnsIn(BaseModel):
    messages: List[OfflineMessageIn] = Field(min_length=1, max_length=200)


OFFLINE_CATEGORIES = ("chat", "imported")


@router.post("/conversations/{cid}/offline-turns")
async def append_offline_turns(cid: str, req: OfflineTurnsIn, p: Principal = Depends(require_principal)):
    """Turns answered ON THE PHONE while the server was unreachable (SPEC
    §16.9): stored as they are, after the active branch, flagged `offline`.
    Nothing is re-run here. Idempotent on `client_id`: a retried sync skips
    the messages already stored and chains the rest after them."""
    conv, acc = await svc.readable(cid, p, write=True)
    if conv["read_only"] or (conv.get("category") or "chat") not in OFFLINE_CATEGORIES:
        raise ApiError(409, "history.read_only", "offline turns go to chats only")
    st = svc.store()
    known = {(m.get("meta") or {}).get("client_id"): m["id"]
             for m in st.all_messages(cid) if (m.get("meta") or {}).get("offline")}
    parent = conv.get("current_leaf_id")
    added = skipped = 0
    for m in req.messages:
        if m.client_id in known:
            parent = known[m.client_id]
            skipped += 1
            continue
        stored = st.add_message(cid, m.role, m.content, parent, channel="app", model=m.model,
                                meta={"offline": True, "client_id": m.client_id},
                                created_at=m.created_at)
        known[m.client_id] = parent = stored["id"]
        added += 1
    if parent:
        st.update_conversation(cid, {"current_leaf_id": parent})
    _forget_sessions(cid, p)
    conv, acc = await svc.readable(cid, p, write=True)
    return {"conversation": svc.public_conversation(conv, acc), "added": added, "skipped": skipped}


def _forget_sessions(cid: str, p: Principal) -> None:
    """Live sessions bound to `cid` (the caller's, or another member's of a
    shared conversation) reload their context at the next turn."""
    from .. import orchestrator
    for s in orchestrator.SESSIONS.values():
        if getattr(s, "conversation_id", None) == cid:
            s.history = []


class SecondOpinionIn(BaseModel):
    model: str = Field(min_length=1, max_length=120)
    question: str = Field("", max_length=4000)


@router.post("/conversations/{cid}/second-opinion")
async def second_opinion(cid: str, req: SecondOpinionIn, p: Principal = Depends(require_principal)):
    """SPEC §193.2: ask another model — an API model of the person's — for an independent opinion on this
    conversation, without changing its model; the answer is added to the chat as a message with the model's name."""
    from .. import advisor
    conv, _acc = await svc.readable(cid, p, write=True)
    if conv["read_only"]:
        raise ApiError(409, "history.read_only", "this conversation is read-only")
    return await advisor.second_opinion(p, conv, req.model, req.question)


class RegenerateIn(BaseModel):
    model: Optional[str] = Field(None, max_length=64)
    thinking: Optional[bool] = None
    reasoning_level: Optional[str] = Field(None, max_length=16)


@router.post("/conversations/{cid}/regenerate")
async def regenerate(cid: str, req: Optional[RegenerateIn] = None,
                     p: Principal = Depends(require_principal)):
    """New answer to the last user message of the active branch, as a SIBLING
    of the previous answer (both remain; see `siblings`). Images and files of
    the original turn are not stored, so they are not sent again."""
    from .. import orchestrator
    conv, acc = await svc.readable(cid, p, write=True)
    if conv["read_only"]:
        raise ApiError(409, "history.read_only", "this conversation is read-only")
    st = svc.store()
    leaf = st.get_message(conv.get("current_leaf_id") or "")
    user_msg = leaf if leaf and leaf["role"] == "user" else (
        st.get_message(leaf.get("parent_id") or "") if leaf else None)
    if user_msg is None or user_msg["role"] != "user":
        raise ApiError(409, "history.cannot_regenerate", "nothing to regenerate")
    from .. import turns
    sess = orchestrator.get_session(p, None)
    # The regenerated answer is a turn like any other (SPEC §16.8): registered,
    # so `GET …/turn` and `attach` see it running (and can stream or stop it),
    # and every way it ends writes its final status.
    turn_id = "regen-" + uuid.uuid4().hex[:12]
    run: Optional[turns.TurnRun] = None
    if turns.running(cid) is None:
        # no user_text: the question is already on screen, an attaching
        # client must not draw it twice
        run = turns.TurnRun(turn_id, p.user_id, "api", "",
                            person=spaces.person(p), space=spaces.notify_space(p))
        run.notify_detached = False         # the caller waits for this HTTP answer
        run.sess = sess
        turns.reserve(cid, run)

    async def on_delta(d: str) -> None:
        if run is not None:
            await run.emit({"type": "text_delta", "turn_id": turn_id, "delta": d})

    async def on_status(s: str) -> None:
        if run is not None:
            await run.emit({"type": "status", "turn_id": turn_id, "text": s})

    status, err = "done", None
    try:
        async with sess.lock:
            task = asyncio.ensure_future(orchestrator.start_turn(
                p, sess, user_msg["content"], None, (req.model if req else None),
                on_delta=on_delta, on_status=on_status, turn_id=turn_id,
                conversation_id=cid, regenerate_of=user_msg["id"], client="api",
                on_event=run.emit if run is not None else None,
                thinking=req.thinking if req else None,
                reasoning_level=req.reasoning_level if req else None))
            if run is not None:
                run.task = task
            try:
                res = await task
            except asyncio.CancelledError:
                cur = asyncio.current_task()
                if task.cancelled() and cur is not None and not cur.cancelling():
                    # stopped from an attached client (`cancel`), not this request
                    raise ApiError(409, "turn.cancelled", "the turn was stopped")
                raise
    except asyncio.CancelledError:
        status, err = "error", "cancelled"
        raise
    except ApiError as e:
        status, err = "error", ("cancelled" if e.code == "turn.cancelled" else e.code)
        if run is not None:
            await run.emit({"type": "error", "turn_id": turn_id, "code": e.code, "message": e.message})
        raise
    except Exception:
        status, err = "error", "internal"
        if run is not None:
            await run.emit({"type": "error", "turn_id": turn_id, "code": "internal",
                            "message": "internal error"})
        raise
    finally:
        orchestrator.SESSIONS.pop(sess.id, None)
        if run is not None:
            await turns.finish(run, status, err)
    _forget_sessions(cid, p)
    if run is not None:
        await run.emit({"type": "done", "turn_id": turn_id, "conversation_id": cid,
                        "message_id": res.message_id, "expect_followup": False, "timings": {}})
    conv, acc = await svc.readable(cid, p, write=True)
    msg = st.get_message(res.message_id or "")
    kids = st.children(cid)
    return {"conversation": svc.public_conversation(conv, acc),
            "message": svc.public_message(msg, kids.get(msg.get("parent_id"))) if msg else None,
            "text": res.text, "timings": res.timings}


@router.post("/conversations/{cid}/title")
async def retitle(cid: str, p: Principal = Depends(require_principal)):
    """Generate the title again with the model (overrides a manual title)."""
    await svc.readable(cid, p, write=True)
    title = await svc.generate_title(cid, force=True)
    if title is None:
        raise ApiError(503, "history.title_unavailable", "title could not be generated")
    conv, acc = await svc.readable(cid, p, write=True)
    return svc.public_conversation(conv, acc)


# ── export / import ─────────────────────────────────────────────────────────

@router.get("/conversations/{cid}/export")
async def export_one(cid: str, format: str = Query("json", pattern="^(json|markdown|md)$"),
                     p: Principal = Depends(require_principal)):
    conv, acc = await svc.readable(cid, p)
    name = f"conversation-{cid[:8]}"
    if format in ("markdown", "md"):
        return PlainTextResponse(svc.to_markdown(conv), media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    doc = {"format": svc.EXPORT_FORMAT, "version": svc.EXPORT_VERSION, "exported_at": time.time(),
           **svc.export_conversation(conv, acc)}
    return JSONResponse(doc, headers={"Content-Disposition": f'attachment; filename="{name}.json"'})


@router.get("/export")
async def export_all(include_archived: bool = True,
                     scope: str = Query("all", pattern=SCOPE_PATTERN),
                     p: Principal = Depends(require_principal)):
    st = svc.store()
    acc = await svc.access(p)
    owners = acc.scoped(scope)
    convs: List[Dict[str, Any]] = st.list_conversations(
        owners, archived=None if include_archived else False, limit=1_000_000, viewer=acc.viewer,
        vis=acc.vis())
    # SPEC §805.7: the other person's chats of a shared folder are not in MY export
    convs = [c for c in convs if c["owner"] == acc.user_id or c["owner"] in acc.groups
             or c.get("author") == acc.viewer]
    doc = svc.export_document(convs, st.list_projects(owners, viewer=acc.user_id, vis=acc.vis()), acc)
    return JSONResponse(doc, headers={"Content-Disposition": 'attachment; filename="history.json"'})


@router.post("/import")
async def import_history(request: Request, p: Principal = Depends(require_principal)):
    try:
        doc = await request.json()
    except ValueError:
        raise ApiError(422, "history.import_invalid", "body must be JSON")
    if getattr(p, "space", None) is not None:
        # SPEC §54: imports land in the personal space; moving chats into a
        # work space is the audited «Sposta in…» of Phase 1 PR 10
        raise ApiError(409, "history.import_personal_only", "import into the personal space")
    return svc.import_document(p.user_id, doc)


# ── every space at once: the chat apps' «Recenti» and «Progetti» (SPEC §78) ──
# ERI Chat has no space switcher: a chat lives in a space, and the lists show
# the person's chats of every space they belong to NOW, each row carrying its
# space. Each space is read with its own reach (the rules of `svc.sees`, SPEC
# §54.2): another member's private chat, or a space the person has left, never
# shows. A request made inside a space is refused: this is the personal view.

_WS_ID = re.compile(r"ws_[0-9A-HJKMNP-TV-Z]{26}")


async def _reaches(p: Principal) -> List[Tuple[Optional[Dict[str, str]], svc.Access]]:
    """The personal reach, then one per work space the person is a member of."""
    from .. import brain, spaces
    if getattr(p, "space", None) is not None:
        raise ApiError(422, "history.personal_only",
                       "list every space from the personal context (no X-Brain-Space)")
    out: List[Tuple[Optional[Dict[str, str]], svc.Access]] = [(None, await svc.access(p))]
    if not spaces.enabled() or p.unrestricted:
        return out
    try:
        d = await brain._req("GET", brain._m("/v1/internal/space-scopes"), timeout=8)
    except ApiError:
        return out          # spaces unreachable: the personal list, as before
    seen = set()
    for row in (d or {}).get("scopes") or []:
        sid = str((row or {}).get("space_id") or "")
        if not _WS_ID.fullmatch(sid) or sid in seen:
            continue
        seen.add(sid)
        try:
            wp = await spaces.apply(p, sid)     # eri-brain-api: is the person a member now?
        except ApiError:
            continue                            # not a member: never listed, never named
        sp = getattr(wp, "space", None)
        if sp is None or sp.id != sid:
            continue
        out.append(({"id": sid, "name": sp.name or ""}, await svc.access(wp)))
    return out


def _space_wanted(space: Optional[str], sp: Optional[Dict[str, str]]) -> bool:
    if not space:
        return True
    if space == "personal":
        return sp is None
    return sp is not None and sp["id"] == space


@router.get("/spaces/conversations")
async def list_conversations_everywhere(
        space: Optional[str] = Query(None, max_length=40, description="'personal' or a ws_ id"),
        pinned: Optional[bool] = None, archived: Optional[bool] = False,
        channel: Optional[str] = Query(None, max_length=16),
        category: Optional[List[str]] = Query(None),
        before: Optional[float] = None, limit: int = Query(50, ge=1, le=200),
        agent: Optional[List[str]] = Query(None),
        p: Principal = Depends(require_principal)):
    """The person's chats of every space, newest first; work rows carry
    `space_id` and `space {id, name}`, personal rows are as in §16."""
    st = svc.store()
    cats = _categories(category)
    agents_ = _agents_filter(agent)
    reaches = await _reaches(p)
    rows: List[Dict[str, Any]] = []
    for sp, acc in reaches:
        if not _space_wanted(space, sp):
            continue
        for r in svc.attach_seen(st.list_conversations(
                acc.scoped("all"), None, False, pinned, archived, channel, before, limit + 1,
                viewer=acc.viewer, categories=cats, vis=acc.vis(), agents=agents_), acc):
            if not svc.sees(r, acc):
                continue        # belt and braces: the store's clause and the rule agree
            row = svc.public_conversation(svc.view(r, acc), acc)
            if sp is not None:
                row["space"] = sp
            rows.append(row)
    rows.sort(key=lambda r: (r.get("updated_at") or 0), reverse=True)
    more = len(rows) > limit
    rows = rows[:limit]
    return {"results": rows, "next_before": rows[-1]["updated_at"] if more and rows else None,
            "spaces": [sp for sp, _ in reaches if sp is not None]}


@router.get("/spaces/projects")
async def list_projects_everywhere(archived: Optional[bool] = None,
                                   p: Principal = Depends(require_principal)):
    """Chat folders of every space: personal first, then each work space's."""
    st = svc.store()
    reaches = await _reaches(p)
    out: List[Dict[str, Any]] = []
    for sp, acc in reaches:
        if sp is not None:
            await work_folders.sync_reach(acc)  # SPEC §98: every work project has its folder
        for r in st.list_projects(acc.scoped("all"), archived, viewer=acc.user_id, vis=acc.vis()):
            row = svc.public_project(r, acc)
            if sp is not None:
                if not svc.folder_visible(r, acc):
                    continue
                row["space"] = sp
            out.append(row)
    return {"results": out, "spaces": [sp for sp, _ in reaches if sp is not None]}
