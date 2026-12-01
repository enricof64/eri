# SPDX-License-Identifier: AGPL-3.0-only
"""Merging a personal chat folder into a work project (SPEC §98.9).

A person merges one of their PERSONAL chat folders into an existing ERI Work
project. The chats, their ERI Code sessions, and their artifacts move into
the project's managed folder; the personal folder is archived. Project links
(Nextcloud, code paths) are added if not already present.

    POST /v1/history/projects/{pid}/merge
         {target_space_id, target_project_id, dry_run=true, share_chats=false,
          plan_id?}

The person must be an owner or admin of the target work space (as for
«Trasforma», §98.4). The project's chat folder is ensured first
(`work_folders.sync_space`). The folder's instructions are APPENDED to the
project's under a heading `## <folder name>` (once: a re-run adds nothing) and
its Nextcloud / server folders become project links (`nextcloud_folder`,
`code_path`), existing ones skipped. A dry run shows what would move, what
blocks it and what the project gains; the commit needs its `plan_id`. Nothing
is deleted: the personal folder is archived.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import sqlite3
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import brain, project_local, project_move, work_folders
from .auth import Principal, require_principal
from .errors import ApiError
from .history import service as hsvc

log = logging.getLogger("brain-assist.work_merge")

router = APIRouter()

_locks: Dict[str, asyncio.Lock] = {}


class MergeIn(BaseModel):
    target_space_id: str = Field(..., min_length=3, max_length=80)
    target_project_id: str = Field(..., min_length=1, max_length=80)
    dry_run: bool = True
    share_chats: bool = False
    plan_id: Optional[str] = Field(None, max_length=80)


def _conns() -> Dict[str, Callable[[], sqlite3.Connection]]:
    """Get store connections (reuse from project_move)."""
    return project_move._conns()


def _q(conns, store: str, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    """Execute query (reuse from project_move)."""
    return project_move._q(conns, store, sql, args)


def _in(ids: List[str]) -> Tuple[str, List[str]]:
    """Build IN clause (reuse from project_move)."""
    return project_move._in(ids)


def _row(store: str, table: str, r: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
    """Build a move row (reuse from project_move)."""
    return project_move._row(store, table, r, after)


def _make_plan_id(folder_id: str, project_id: str, chat_ids: List[str], share_chats: bool,
                  instructions_hash: str, links_key: str, counts_key: str) -> str:
    """Generate stable plan_id from the merge state."""
    h = hashlib.sha256()
    h.update(json.dumps({
        "folder_id": folder_id,
        "project_id": project_id,
        "chat_ids": sorted(chat_ids),
        "share_chats": share_chats,
        "instructions_hash": instructions_hash,
        "links_key": links_key,
        "counts_key": counts_key
    }, sort_keys=True).encode())
    return "mg_" + h.hexdigest()[:24]


def collect_merge(folder: Dict[str, Any], dest: Dict[str, Any], project: Dict[str, Any],
                  person: str, share_chats: bool, scope_id: str, space_id: str,
                  conns: Optional[Dict[str, Callable[[], sqlite3.Connection]]] = None
                  ) -> Tuple[List[Dict[str, Any]], Dict[str, int], Dict[str, int]]:
    """Collect rows to move from personal folder to project.

    Returns (rows, counts, blockers) following project_move patterns.
    """
    conns = conns or _conns()
    rows: List[Dict[str, Any]] = []
    blockers = {
        "code_open": 0, "running_turns": 0, "pending_approvals": 0,
        "active_followups": 0, "running_schedules": 0, "busy_memory": 0
    }

    # Conversations of the personal folder
    convs = {c["id"]: c for c in _q(conns, "history",
                                     "SELECT * FROM conversations WHERE project_id=? AND owner=? AND deleted_at IS NULL",
                                     (folder["id"], person))}
    conv_ids = list(convs.keys())

    # Update conversations: move to project's managed folder, update visibility
    for c in convs.values():
        after = {
            "owner": scope_id,
            "space_id": space_id,
            "author": person,
            "visibility": "project" if share_chats else "private",
            "project_id": dest["id"]
        }
        rows.append(_row("history", "conversations", c, after))

    # ERI Code sessions of those chats
    ph, args = _in(conv_ids)
    sessions = _q(conns, "code",
                  f"SELECT * FROM code_sessions WHERE conversation_id IN ({ph}) AND status<>'deleted'",
                  args)

    for s in sessions:
        if s["status"] not in project_move._CODE_CLOSED:
            blockers["code_open"] += 1
            continue
        after = {
            "owner": scope_id,
            "space_id": space_id,
            "project_id": project["id"],
            "author": person,
            "visibility": "project" if share_chats else "private",
            "project_slug": project.get("slug")
        }
        rows.append(_row("code", "code_sessions", s, after))

    # Memory episodes of those chats
    for e in _q(conns, "history",
                f"SELECT id, status FROM memory_episodes WHERE conversation_id IN ({ph}) AND status IN ('open','pending','processing')",
                args):
        if e["status"] == "processing":
            blockers["busy_memory"] += 1
        else:
            rows.append(_row("history", "memory_episodes", e, {"status": "moved"}))

    # Turn runs streaming
    since = time.time() - project_move._STREAMING_S
    blockers["running_turns"] = len(_q(conns, "history",
                                        f"SELECT conversation_id FROM turn_runs WHERE conversation_id IN ({ph}) AND status='streaming' AND updated_at>?",
                                        (*args, since)))

    # Pending approvals
    blockers["pending_approvals"] = len(_q(conns, "approvals",
                                            f"SELECT id FROM approvals WHERE conversation_id IN ({ph}) AND status='pending'",
                                            args))

    # Artifacts of those chats
    for a in _q(conns, "artifacts",
                f"SELECT * FROM artifacts WHERE conversation_id IN ({ph})",
                args):
        if a["conversation_id"] in convs:
            rows.append(_row("artifacts", "artifacts", a,
                           {"owner": scope_id, "space_id": space_id}))

    # Followups of those chats
    for f in _q(conns, "followups",
                f"SELECT * FROM followups WHERE conversation_id IN ({ph})",
                args):
        if f["state"] == "active":
            blockers["active_followups"] += 1
        elif f["conversation_id"] in convs:
            rows.append(_row("followups", "followups", f,
                           {"owner": scope_id, "space_id": space_id}))

    # Schedules with those chats
    for s in _q(conns, "schedules",
                f"SELECT * FROM schedules WHERE owner=? AND space_id IS NULL AND conversation_id IN ({ph})",
                (person, *args)):
        if _q(conns, "schedules",
              "SELECT id FROM schedule_runs WHERE schedule_id=? AND status IN ('queued','running')",
              (s["id"],)):
            blockers["running_schedules"] += 1
            continue
        after = {
            "owner": scope_id,
            "space_id": space_id,
            "project_id": project["id"],
            "run_as": person,
            "principal": None
        }
        rows.append(_row("schedules", "schedules", s, after))

    # Archive the personal folder itself
    rows.append(_row("history", "projects", folder, {"archived": 1}))

    counts = {
        "chats": len(convs),
        "chats_shared": sum(1 for r in rows if r["table"] == "conversations"
                           and r["after"].get("visibility") == "project"),
        "chats_private": sum(1 for r in rows if r["table"] == "conversations"
                            and r["after"].get("visibility") == "private"),
        "code_sessions": sum(1 for r in rows if r["table"] == "code_sessions"),
        "artifacts": sum(1 for r in rows if r["table"] == "artifacts"),
        "schedules": sum(1 for r in rows if r["table"] == "schedules"),
        "followups": sum(1 for r in rows if r["table"] == "followups"),
        "memory_episodes_closed": sum(1 for r in rows if r["table"] == "memory_episodes")
    }

    return rows, counts, blockers


INSTRUCTIONS_MAX = 8000                 # mem0-api's limit on a project's instructions


def instructions_block(folder: Dict[str, Any]) -> str:
    """The folder's instructions as appended to the project's: under a heading."""
    text = (folder.get("instructions") or "").strip()
    return f"## {folder.get('name') or 'Chat folder'}\n\n{text}" if text else ""


async def _build_preview(folder: Dict[str, Any], dest: Dict[str, Any], project: Dict[str, Any],
                         person: str, share_chats: bool, scope_id: str, space_id: str,
                         space: Dict[str, Any]) -> Dict[str, Any]:
    """Build the dry-run preview with counts, blockers, and what would be added."""
    conns = _conns()

    # Get conversations
    convs = {c["id"]: c for c in _q(conns, "history",
                                     "SELECT * FROM conversations WHERE project_id=? AND owner=? AND deleted_at IS NULL",
                                     (folder["id"], person))}
    conv_ids = list(convs.keys())

    rows, counts, blockers = collect_merge(folder, dest, project, person, share_chats,
                                          scope_id, space_id, conns)
    blockers = {k: v for k, v in blockers.items() if v > 0}

    # Instructions: appended under a heading, never overwriting the project's
    block = instructions_block(folder)
    project_instructions = (project.get("instructions") or "").strip()
    new_instructions = None
    if block and block not in project_instructions:
        new_instructions = f"{project_instructions}\n\n{block}" if project_instructions else block
        if len(new_instructions) > INSTRUCTIONS_MAX:
            blockers["instructions_too_long"] = 1
    instructions_hash = hashlib.sha256((new_instructions or "").encode()).hexdigest()[:16]

    # Links from knowledge_folders
    links_to_add: List[Dict[str, str]] = []
    skipped_links: List[Dict[str, Any]] = []
    existing_links = {(link.get("kind"), link.get("ref")) for link in (project.get("links") or [])}

    # Parse knowledge_folders (may be JSON string)
    kfs = folder.get("knowledge_folders") or []
    if isinstance(kfs, str):
        try:
            kfs = json.loads(kfs)
        except (ValueError, TypeError):
            kfs = []

    for kf in kfs:
        if not isinstance(kf, dict):
            continue
        provider = kf.get("provider")
        path = kf.get("path")

        if provider == "nextcloud":
            link = {"kind": "nextcloud_folder", "ref": path}
            if (link["kind"], link["ref"]) not in existing_links:
                links_to_add.append(link)
            else:
                skipped_links.append({"provider": provider, "path": path, "reason": "already_linked"})
        elif provider == "local":
            code = project_local.folder_code_path(path)
            if code:
                link = {"kind": "code_path", "ref": code}
                if (link["kind"], link["ref"]) not in existing_links:
                    links_to_add.append(link)
                else:
                    skipped_links.append({"provider": provider, "path": path, "reason": "already_linked"})
            else:
                skipped_links.append({"provider": provider, "path": path, "reason": "not_a_code_folder"})

    links_key = json.dumps(sorted([f"{link['kind']}:{link['ref']}" for link in links_to_add]))

    counts_key = json.dumps(counts, sort_keys=True)
    plan_id = _make_plan_id(folder["id"], project["id"], conv_ids, share_chats,
                           instructions_hash, links_key, counts_key) if rows else ""

    return {
        "dry_run": True,
        "folder": hsvc.public_project(folder),
        "target": {"id": space["id"], "name": space.get("name") or ""},
        "project": {"id": project["id"], "name": project.get("name") or ""},
        "chat_folder_id": dest["id"],
        "counts": counts,
        "blockers": blockers,
        "adds": {
            "instructions": bool(new_instructions),
            "links": links_to_add,
            "skipped": skipped_links
        },
        "options": {"share_chats": share_chats},
        "plan_id": plan_id,
        "_instructions": new_instructions,
    }


def _public(preview: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in preview.items() if not k.startswith("_")}


@router.post("/v1/history/projects/{pid}/merge")
async def merge_folder(pid: str, req: MergeIn, p: Principal = Depends(require_principal)):
    """«Unisci a un progetto»: one of my personal chat folders into an ERI Work
    project (dry run first)."""
    from . import spaces as spaces_mod
    if not spaces_mod.enabled():
        raise ApiError(404, "spaces.disabled", "spaces are not enabled on this server")
    if getattr(p, "space", None) is not None:
        raise ApiError(422, "history.personal_only", "merge from the personal context (no X-Brain-Space)")
    if p.unrestricted:
        raise ApiError(403, "move.person_only", "a folder is merged by a person")
    person = p.user_id
    st = hsvc.store()
    folder = st.get_project(pid)
    if folder is None or folder.get("owner") != person or folder.get("space_id"):
        raise ApiError(404, "history.project_not_found", "project not found")
    if (folder.get("kind") or "user") != "user":
        raise ApiError(409, "history.system_project", "system folders cannot be merged")
    if not work_folders._WS_ID.fullmatch(req.target_space_id):
        raise ApiError(404, "space.not_found", "space not found")
    space = await work_folders._target(person, req.target_space_id)
    scope_id, space_id = str(space.get("scope_id") or ""), space["id"]

    lock = _locks.setdefault(f"merge:{pid}", asyncio.Lock())
    async with lock:
        folder = st.get_project(pid) or folder
        # the project's chat folder exists (SPEC §98.1)
        await work_folders.sync_space(space_id, scope_id, person, space.get("project_scope") == "all",
                                      force=True)
        projects = await brain.space_projects(space_id, person)
        project = next((x for x in projects if str((x or {}).get("id")) == req.target_project_id), None)
        if project is None:
            raise ApiError(404, "project.not_found", "project not found")
        if project.get("status") == "archived":
            raise ApiError(409, "merge.project_archived", "the project is archived")
        dest = next(iter(st.execute("SELECT * FROM projects WHERE owner=? AND space_id=? AND "
                                    "brain_project_id=?", (scope_id, space_id, project["id"]))), None)
        if dest is None:
            raise ApiError(409, "merge.no_folder", "the project has no chat folder yet")

        preview = await _build_preview(folder, dest, project, person, req.share_chats, scope_id,
                                       space_id, space)
        if req.dry_run:
            return _public(preview)
        if preview["blockers"]:
            return work_folders._fail(409, "move.blocked", "something keeps these chats where they are",
                                      {"merge": _public(preview)})
        if req.plan_id != preview["plan_id"]:
            return work_folders._fail(409, "merge.plan_changed",
                                      "the folder or the project changed since the preview: check it again",
                                      {"merge": _public(preview)})
        rows, counts, _ = await asyncio.to_thread(collect_merge, folder, dest, project, person,
                                                  req.share_chats, scope_id, space_id)
        # 1-2. what the project gains, as the person (a refusal stops before any chat moves)
        try:
            if preview["_instructions"]:
                await brain.patch_space_project(space_id, project["id"], person,
                                                {"instructions": preview["_instructions"]})
            for lk in preview["adds"]["links"]:
                await brain.set_project_link(space_id, project["id"], person,
                                             {"kind": lk["kind"], "ref": lk["ref"], "role": None,
                                              "mirror_of": None, "meta": {}})
        except ApiError as e:
            return work_folders._fail(e.status_code, e.code, e.message)
        # 3. the rows (schedules get a principal of the space)
        await project_move.principals(rows, {"target": {"kind": "work", "id": space_id}}, p)
        await asyncio.to_thread(project_move.apply_rows, rows)
        work_folders.forget(space_id)
        project_move._forget_caches()
        log.info("merge: folder=%s into project=%s of space=%s by=%s chats=%d code=%d links=%d",
                 pid, project["id"], space_id, person, counts["chats"], counts["code_sessions"],
                 len(preview["adds"]["links"]))
        return {**_public(preview), "dry_run": False, "merged": True, "folder_id": dest["id"],
                "space_id": space_id, "brain_project_id": project["id"], "archived_folder_id": pid}
