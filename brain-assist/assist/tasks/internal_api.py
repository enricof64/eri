# SPDX-License-Identifier: MPL-2.0
"""`/v1/internal/tasks/*` (SPEC §36.11): a person's tasks for the OTHER
services of the install, on that person's own store.

eri-brain-api uses it for the task layer of `/v1/ask`, the task section of
`/v1/today` (the dashboard's Oggi and the phone's Today screen), the KPI of
`/v1/stats`, `/v1/timeline` and its `/v1/tasks/*` routes (the dashboard's Task
tab and the MCP task tools). Before 2026-10-13 all of those read ONE Vikunja
account, the owner's (`VIKUNJA_TOKEN`); now each `user_id` resolves to its
own backend (`resolve.py`: CalDAV by default, or that person's own Vikunja).

Auth: the internal service token (`INTERNAL_TOKEN`, the same one the host's
cron uses for `/v1/internal/jobs/*`), container to container only. The caller
decides `user_id` and is trusted to have authorised it (eri-brain-api clamps it to
the request's actor with `norm_user` first). Never exposed by the dashboard's
nginx (`/assist/` allows a fixed list; `/api/v1/internal/` is a 404).

Tasks travel in a slim, stable shape: `id` is the task's short `ref`, the
handle ERI's tools and the old app already use.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from ..dates import tz as home_tz
from .. import warmcache
from ..errors import ApiError
from ..internal import require_internal
from . import resolve, service
from .model import Task, TaskList

router = APIRouter(prefix="/v1/internal/tasks", dependencies=[Depends(require_internal)])

_USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


def _user(user_id: str) -> str:
    u = (user_id or "").strip().lower()
    if not _USER_RE.match(u):
        raise ApiError(422, "tasks.invalid", "user_id is required")
    return u


def slim(t: Task, lists: Optional[Dict[str, TaskList]] = None) -> Dict[str, Any]:
    tl = (lists or {}).get(t.list_id)
    return {"id": t.ref, "title": t.title, "notes": t.notes, "done": t.done,
            "due": t.due, "priority": t.priority, "list_id": t.list_id,
            "list": tl.name if tl else "", "labels": list(t.labels),
            "completed_at": t.completed_at, "assigned_to": t.assigned_to,
            "project_id": t.project_id}


def _list_json(tl: TaskList) -> Dict[str, Any]:
    return {"id": tl.id, "name": tl.name, "readonly": tl.readonly, "shared": tl.shared}


async def _ctx_or_none(user_id: str):
    r = await resolve.resolve(user_id)
    if r.backend is None:
        return None, r
    return service.Ctx(user_id, r.backend, r.kind, r.default_list), r


async def _body(request: Request) -> Dict[str, Any]:
    try:
        d = await request.json()
    except ValueError:
        raise ApiError(422, "tasks.invalid", "body must be JSON")
    if not isinstance(d, dict):
        raise ApiError(422, "tasks.invalid", "body must be a JSON object")
    return d


def _changes(d: Dict[str, Any]) -> Dict[str, Any]:
    keep = ("title", "notes", "done", "due", "priority", "labels", "project_id")
    return {k: d[k] for k in keep if k in d}


@router.get("/lists")
async def lists(user_id: str = Query(...)):
    """`{configured, backend, lists, default_list_id}`; not configured is an
    answer (`configured: false`), not an error: most callers just show nothing."""
    uid = _user(user_id)
    ctx, r = await _ctx_or_none(uid)
    if ctx is None:
        return {"user_id": uid, "configured": False, "backend": None, "reason": r.reason,
                "lists": [], "default_list_id": None}
    ls = await ctx.backend.lists()
    default = await service.default_list(ctx, ls) if ls else None
    return {"user_id": uid, "configured": True, "backend": r.kind,
            "lists": [_list_json(tl) for tl in ls],
            "default_list_id": default.id if default else None}


@router.get("")
async def tasks(user_id: str = Query(...), done: str = Query("false", pattern="^(true|false|all)$"),
                list_id: Optional[str] = Query(None, max_length=500)):
    """`{configured, backend, tasks}`: the person's tasks across their lists
    (`done`: false = open, true = completed, all). `mine` is false for an open
    task of a shared list assigned to somebody else (theirs to do, §36.9)."""
    uid = _user(user_id)
    ctx, r = await _ctx_or_none(uid)
    if ctx is None:
        return {"user_id": uid, "configured": False, "backend": None, "reason": r.reason, "tasks": []}
    ls, ts = await service.all_tasks(ctx)
    by_id = {tl.id: tl for tl in ls}
    out: List[Dict[str, Any]] = []
    for t in ts:
        if done != "all" and t.done != (done == "true"):
            continue
        if list_id and t.list_id != list_id:
            continue
        out.append({**slim(t, by_id), "mine": service.mine_to_do(t, uid)})
    return {"user_id": uid, "configured": True, "backend": r.kind, "tasks": out,
            "now": datetime.now(home_tz()).isoformat()}


@router.post("", status_code=201)
async def create(request: Request, user_id: str = Query(...)):
    """`{title, list_id?, notes?, due?, priority?, labels?}` → the task."""
    uid = _user(user_id)
    d = await _body(request)
    ctx = await service.for_user(uid)
    raw = _changes(d)
    raw["title"] = d.get("title")
    lid = d.get("list_id")
    t = await service.create(ctx, str(lid) if lid else None, raw)
    ls = {tl.id: tl for tl in await ctx.backend.lists()}
    return slim(t, ls)


async def _find(ctx, ref: str) -> Task:
    t = await service.find_by_ref(ctx, ref)
    if t is None:
        raise ApiError(404, "tasks.not_found", "task not found")
    return t


@router.patch("/{ref}")
async def update(ref: str, request: Request, user_id: str = Query(...)):
    """Partial update by `ref` (`title, notes, done, due, priority, labels`;
    `due: null` clears it; `list_id` moves the task to another list)."""
    uid = _user(user_id)
    d = await _body(request)
    ctx = await service.for_user(uid)
    cur = await _find(ctx, ref)
    ch = _changes(d)
    t = await service.update(ctx, cur.list_id, cur.id, ch) if ch else cur
    target = str(d.get("list_id") or "")
    if target and target != t.list_id:
        t.list_id = target
        made = await ctx.backend.create(target, t)
        await ctx.backend.delete(cur.list_id, cur.id)
        warmcache.invalidate()
        t = made
    ls = {tl.id: tl for tl in await ctx.backend.lists()}
    return slim(t, ls)


@router.delete("/{ref}", status_code=204)
async def delete(ref: str, user_id: str = Query(...)):
    uid = _user(user_id)
    ctx = await service.for_user(uid)
    cur = await _find(ctx, ref)
    await ctx.backend.delete(cur.list_id, cur.id)
    warmcache.invalidate()
    return Response(status_code=204)
