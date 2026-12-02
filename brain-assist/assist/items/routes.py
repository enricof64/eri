# SPDX-License-Identifier: AGPL-3.0-only
"""`GET /v1/items` (apps, Bearer `sbmcp_*`) and `GET /v1/internal/items`
(mem0-api's proxy for the dashboard and MCP, internal token + `user_id`).

Read only. Writes go to the native APIs, addressed by the id after the prefix."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query

from .. import spaces as _spaces
from ..auth import Principal, require_principal
from ..errors import ApiError
from ..internal import require_internal
from . import build as _build
from . import projects as _projects

router = APIRouter(prefix="/v1/items")
internal = APIRouter(prefix="/v1/internal/items", dependencies=[Depends(require_internal)])

_USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


async def _items(uid: str, type: Optional[str], project: str, due: str, assignee: str, status: str,
                 q: str, limit: int) -> Dict[str, Any]:
    return await _build.build(uid, type_=type, project=project, due=due, assignee=assignee,
                              status=status, q=q, limit=limit)


@router.get("")
async def list_items(type: Optional[str] = Query(None, max_length=10),
                     project: str = Query("", max_length=64), due: str = Query("", max_length=30),
                     assignee: str = Query("", max_length=64),
                     status: str = Query("open", max_length=8), q: str = Query("", max_length=200),
                     limit: int = Query(_build.LIMIT_DEFAULT, ge=1, le=_build.LIMIT_MAX),
                     p: Principal = Depends(require_principal)):
    """The caller's tasks and tickets in one list: `{items, total, truncated,
    partial: [{space_id, error}], tasks_available}`. `type` task|ticket, `project`
    a project id (or key), `due` today|overdue|week|none|day|day..day, `assignee`
    me|none|user, `status` open (default)|done|all. A space that does not answer
    is left out and named in `partial`, never a 5xx."""
    return await _items(_spaces.person(p), type, project, due, assignee, status, q, limit)


async def _project_choices(uid: str) -> Dict[str, Any]:
    found, failed = await _projects.visible(uid)
    rows = sorted((x for x in found.values() if x.get("status") != "archived"),
                  key=lambda x: (str(x["space_name"]).casefold(), str(x["name"]).casefold()))
    return {"projects": rows, "partial": failed}


@router.get("/projects")
async def list_projects(p: Principal = Depends(require_principal)):
    """The projects the caller may assign a task to, with what each can hold
    (`capabilities.tickets`: only projects with a code base or a tracker)."""
    return await _project_choices(_spaces.person(p))


@internal.get("/projects")
async def internal_projects(user_id: str = Query(...)):
    uid = (user_id or "").strip().lower()
    if not _USER_RE.match(uid):
        raise ApiError(422, "items.invalid", "user_id is required")
    return await _project_choices(uid)


@internal.get("")
async def internal_items(user_id: str = Query(...), type: Optional[str] = Query(None, max_length=10),
                         project: str = Query("", max_length=64), due: str = Query("", max_length=30),
                         assignee: str = Query("", max_length=64),
                         status: str = Query("open", max_length=8), q: str = Query("", max_length=200),
                         limit: int = Query(_build.LIMIT_DEFAULT, ge=1, le=_build.LIMIT_MAX)):
    uid = (user_id or "").strip().lower()
    if not _USER_RE.match(uid):
        raise ApiError(422, "items.invalid", "user_id is required")
    return await _items(uid, type, project, due, assignee, status, q, limit)
