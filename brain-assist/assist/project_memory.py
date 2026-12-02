# SPDX-License-Identifier: AGPL-3.0-only
"""Memory of ONE work project, for whoever the project is shared with.

A work project's memories live in the SPACE's scope (`w-…`, the owner of its chat folder), tagged with
`metadata.project`. A member who joined that one project (`project_scope=selected`) is not allowed the
space's scope as a whole (it holds the other projects' memories too), and their own scope is their PERSONAL
memory: so the project page cannot use the personal memory API for them. These routes read the space scope
on the server, as the person, keep only the memories of THIS project, and never touch the person's own
scope: a viewer sees nothing of the owner's personal memories, ever.

  GET    /v1/history/projects/{id}/memories            viewer, writer, owner
  PATCH  /v1/history/projects/{id}/memories/{mid}      writer, owner
  DELETE /v1/history/projects/{id}/memories/{mid}      writer, owner

`{id}` is the chat folder id or the Brain project id (`pr_…`). Who is who comes from mem0-api's project
members (`can_manage`, `project_role`), the same source as the share sheet; nobody is named here.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import brain, brain_app, shared_folders as sf
from .auth import Principal, require_principal
from .errors import ApiError

router = APIRouter(prefix="/v1/history")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")


def _keys(pr: Dict[str, Any]) -> set:
    return {k.lower() for k in (pr["id"], pr.get("brain_project_id") or "", _slug(pr.get("name") or "")) if k}


def _mine(m: Dict[str, Any], pr: Dict[str, Any]) -> bool:
    """A memory of THIS project in the space's scope (never another project's, never a personal one)."""
    if (m.get("user_id") or "").strip().lower() != (pr["owner"] or "").strip().lower():
        return False
    proj = str(((m.get("metadata") or {}).get("project")) or "").strip().lower()
    return bool(proj) and proj in _keys(pr)


async def _access(pid: str, p: Principal, write: bool = False):
    sf.require_enabled()
    pr = sf.work_folder(pid)
    if pr is None:
        raise ApiError(404, "history.project_not_found", "project not found")
    view = await sf._work_view(pr, sf._person(p), await brain.registry())   # 404 for whoever is no member
    if write and view["role"] == "viewer":
        raise ApiError(403, "shared.read_only", "viewers cannot change the project's memory")
    return pr, view["role"]


@router.get("/projects/{pid}/memories")
async def list_memories(pid: str, p: Principal = Depends(require_principal)):
    pr, role = await _access(pid, p)
    d = await brain_app._req("GET", brain_app._m("/v1/memories/"),
                             params={"user_id": pr["owner"], "limit": 1000}, timeout=20)
    rows: List[Dict[str, Any]] = [m for m in (d.get("results") or []) if _mine(m, pr)]
    rows.sort(key=lambda m: m.get("updated_at") or m.get("created_at") or "", reverse=True)
    return {"role": role, "results": rows[:200]}


class MemoryText(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


async def _own(pid: str, mid: str, p: Principal):
    pr, role = await _access(pid, p, write=True)
    m = await brain_app.memory_get(mid)
    if not _mine(m, pr):
        raise ApiError(404, "not_found", "memory not found")     # not confirming other memories exist
    return pr, role


@router.patch("/projects/{pid}/memories/{mid}")
async def update_memory(pid: str, mid: str, req: MemoryText, p: Principal = Depends(require_principal)):
    await _own(pid, mid, p)
    await brain_app.memory_update(mid, req.text.strip(), confirm=True)
    return {"status": "updated", "id": mid}


@router.delete("/projects/{pid}/memories/{mid}")
async def delete_memory(pid: str, mid: str, p: Principal = Depends(require_principal)):
    await _own(pid, mid, p)
    await brain_app.memory_delete(mid)
    return {"status": "deleted", "id": mid}


# ── instructions: the one managed-folder field a member with the right role may edit ──────────────
# Name, colour, archive and linked folders stay the project's (ERI Work); the custom instructions are the chat
# folder's own text and shape what ERI does in the project's chats: owner/manager and writers change them.

class InstructionsIn(BaseModel):
    instructions: str = Field(max_length=8000)


@router.put("/projects/{pid}/instructions")
async def put_instructions(pid: str, req: InstructionsIn, p: Principal = Depends(require_principal)):
    pr, _ = await _access(pid, p, write=True)
    from .history import service as svc
    svc.store().update_project(pr["id"], {"instructions": req.instructions.strip()})
    return {"id": pr["id"], "instructions": req.instructions.strip()}
