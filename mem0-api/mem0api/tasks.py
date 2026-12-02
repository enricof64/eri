# SPDX-License-Identifier: AGPL-3.0-only
"""Tasks proxy to each person's store through brain-assist (/v1/tasks)."""

import httpx
import os
import re
from datetime import datetime
from fastapi import APIRouter, HTTPException
from typing import Any, Dict, List, Optional
from .identity import _actor, require_writable_user
from .models import TaskCreateRequest, TaskUpdateRequest
from .calendar import _cal_local_tz
from .swr import invalidate as _swr_invalidate

router = APIRouter()

# ── Tasks: each person's OWN task store, through brain-assist (SPEC §36.11) ──
# brain-assist resolves `user_id` to that person's backend (CalDAV on their
# Nextcloud by default, or their own Vikunja, from THEIR `tasks` connector) and
# serves it on `/v1/internal/tasks/*` with its internal service token (the same
# INTERNAL_TOKEN the host's cron uses). Until 2026-10-13 this process read ONE
# Vikunja account, the owner's (`VIKUNJA_TOKEN`): tasks existed for one person.
ASSIST_URL = (os.getenv("ASSIST_URL") or "http://brain-assist:8000").rstrip("/")


def _assist_internal_token() -> str:
    tok = (os.getenv("ASSIST_INTERNAL_TOKEN") or "").strip()
    path = (os.getenv("ASSIST_INTERNAL_TOKEN_FILE") or "").strip()
    if not tok and path:
        try:
            with open(path, encoding="utf-8") as f:
                tok = f.read().strip()
        except OSError:
            tok = ""
    return tok


_TASK_PASS_STATUS = {403, 404, 409, 412, 422, 501, 503, 504}


async def _assist_tasks(method: str, path: str, user: str, *, params: Optional[dict] = None,
                        json_body: Optional[dict] = None, timeout: float = 15.0,
                        base: str = "/v1/internal/tasks") -> Any:
    """One call to brain-assist's `/v1/internal/tasks{path}` for `user` (already
    authorised by the caller). Its `{error: {code, message}}` becomes an
    HTTPException with the same `X-Error-Code` (e.g. 503 `tasks.not_configured`)."""
    tok = _assist_internal_token()
    if not tok:
        raise HTTPException(503, "tasks: ASSIST_INTERNAL_TOKEN is not configured on mem0-api",
                            headers={"X-Error-Code": "tasks.unavailable"})
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.request(method, f"{ASSIST_URL}{base}{path}",
                                params={**(params or {}), "user_id": user}, json=json_body,
                                headers={"Authorization": f"Bearer {tok}"})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"tasks: brain-assist unreachable ({type(e).__name__})",
                            headers={"X-Error-Code": "tasks.unavailable"})
    if method != "GET":
        # a write through us: the home's task list must not show the old one
        _swr_invalidate(f"today:{user}:tasks")
    if r.status_code == 204:
        return None
    if r.status_code >= 400:
        try:
            err = (r.json() or {}).get("error") or {}
        except ValueError:
            err = {}
        status = r.status_code if r.status_code in _TASK_PASS_STATUS else 502
        raise HTTPException(status, err.get("message") or f"tasks: brain-assist answered {r.status_code}",
                            headers={"X-Error-Code": err.get("code") or "tasks.provider_error"})
    return r.json()


async def _own_tasks(user: str, done: str = "false", timeout: float = 15.0) -> Optional[List[dict]]:
    """The tasks of `user`'s own store (`done`: false | true | all), or None
    when that person has no task store linked."""
    d = await _assist_tasks("GET", "", user, params={"done": done}, timeout=timeout)
    return (d.get("tasks") or []) if d.get("configured") else None


def _may_see_tasks(user: str) -> bool:
    """Tasks are personal: the person, a shared group they belong to, admins
    and services. A `reader` grant opens memories, not somebody's to-do list."""
    try:
        return _actor().can_write(user)
    except Exception:
        return False


def _task_due_day(t: dict) -> str:
    return str(t.get("due") or "")[:10]


def _task_overdue(t: dict, now: datetime) -> bool:
    """Same rule as brain-assist (`service.is_overdue`): a due DAY is overdue
    from the next day on, a due TIME from that instant."""
    due = str(t.get("due") or "")
    if not due or t.get("done"):
        return False
    if len(due) == 10:
        return due < now.astimezone(_cal_local_tz()).date().isoformat()
    try:
        return datetime.fromisoformat(due.replace("Z", "+00:00")) < now
    except ValueError:
        return False

# ── Tasks: the caller's own task store (SPEC §36.11) ────────────────────────
# Used by the dashboard's Task tab / Oggi quick-add and by the MCP task tools.
# Each person's tasks live in THEIR store (CalDAV by default, or their own
# Vikunja), resolved by brain-assist; these routes only authorise `user_id`
# (empty = the caller) and forward. Tasks are personal: a `reader` grant on
# somebody does not open their to-do list (`require_writable_user`).
# Task ids are brain-assist's short `ref` (6 hex characters).

_TASK_REF_RE = re.compile(r"^[0-9a-f]{6}$")

def _task_ref(ref: str) -> str:
    r = (ref or "").strip().strip("[]").lower()
    if not _TASK_REF_RE.match(r):
        raise HTTPException(422, "task id must be the 6-character ref", headers={"X-Error-Code": "tasks.invalid"})
    return r

@router.get("/v1/tasks/lists")
async def tasks_lists(user_id: str = ""):
    """`{configured, backend, lists: [{id, name, readonly, shared}], default_list_id}`."""
    return await _assist_tasks("GET", "/lists", require_writable_user(user_id))

@router.get("/v1/tasks/")
async def tasks_list(user_id: str = "", done: str = "false", list_id: Optional[str] = None):
    """`{configured, backend, tasks}`; `done`: false (open) | true | all."""
    if done not in ("true", "false", "all"):
        raise HTTPException(422, "done must be true, false or all")
    params: Dict[str, Any] = {"done": done}
    if list_id:
        params["list_id"] = list_id
    return await _assist_tasks("GET", "", require_writable_user(user_id), params=params)

@router.post("/v1/tasks/")
async def tasks_create(req: TaskCreateRequest):
    user = require_writable_user(req.user_id)
    body = req.model_dump(exclude={"user_id"}, exclude_none=True)
    return await _assist_tasks("POST", "", user, json_body=body)

@router.patch("/v1/tasks/{task_id}")
async def tasks_update(task_id: str, req: TaskUpdateRequest):
    user = require_writable_user(req.user_id)
    # exclude_unset, not exclude_none: `due: null` clears the due date
    body = req.model_dump(exclude={"user_id"}, exclude_unset=True)
    if not body:
        raise HTTPException(422, "nothing to update", headers={"X-Error-Code": "tasks.invalid"})
    return await _assist_tasks("PATCH", f"/{_task_ref(task_id)}", user, json_body=body)

@router.delete("/v1/tasks/{task_id}")
async def tasks_delete(task_id: str, user_id: str = ""):
    ref = _task_ref(task_id)
    await _assist_tasks("DELETE", f"/{ref}", require_writable_user(user_id))
    return {"deleted": ref}


# ── Items: tasks and tickets in ONE read-only list (brain-assist /v1/internal/items) ──
# A thin proxy, like the task routes: brain-assist reads the person's own store and
# their work spaces AS them; this only authorises `user_id` and forwards. Ids are
# `task:<ref>` / `ticket:<id>`; writes keep going to /v1/tasks and the ticket routes.
@router.get("/v1/items")
async def items_list(user_id: str = "", type: Optional[str] = None, project: str = "", due: str = "",
                     assignee: str = "", status: str = "open", q: str = "", limit: int = 200):
    """`{items, total, truncated, partial, tasks_available}`; see brain-assist `GET /v1/items`."""
    params: Dict[str, Any] = {"status": status, "limit": max(1, min(int(limit), 500))}
    for k, v in (("type", type), ("project", project), ("due", due), ("assignee", assignee), ("q", q)):
        if v:
            params[k] = v
    return await _assist_tasks("GET", "", require_writable_user(user_id), params=params,
                               timeout=25.0, base="/v1/internal/items")


@router.get("/v1/items/projects")
async def items_projects(user_id: str = ""):
    """`{projects: [{id, key, name, space_id, space_name, space_kind, capabilities}], partial}`:
    where a task can be filed, and which projects hold tickets."""
    return await _assist_tasks("GET", "/projects", require_writable_user(user_id), base="/v1/internal/items")
