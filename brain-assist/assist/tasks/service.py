# SPDX-License-Identifier: MPL-2.0
"""What routes, tools, the brief and other agents call (SPEC §36.4).

Always the token's own user: tasks are personal; sharing is a property of a
LIST on the backend (a Nextcloud calendar shared with the other person), not
of a scope grant. Other modules (ERI Health's therapy reminders, ERI Agenda,
agents) create tasks with `create_for(user_id, …)`.
"""
from __future__ import annotations

import asyncio
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..auth import Principal
from ..dates import tz as home_tz
from .. import warmcache
from ..errors import ApiError
from . import recur, resolve, shared
from .backend import TaskBackend
from .model import Task, TaskList, clean_changes, format_when, parse_when
from .. import instance as _inst

_UID_RE = re.compile(r"^[A-Za-z0-9._@-]{8,200}$")
DEFAULT_NAMES = ("inbox", "attivita", "attività", "tasks", "task", "promemoria", "reminders",
                 "to do", "todo", "da fare")


@dataclass
class Ctx:
    user_id: str
    backend: TaskBackend
    kind: str
    default_list: str = ""


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return " ".join("".join(ch for ch in s if not unicodedata.combining(ch)).casefold().split())


async def for_user(user_id: str) -> Ctx:
    r = await resolve.resolve(user_id)
    if r.backend is None:
        raise ApiError(503, "tasks.not_configured",
                       "no task store linked for this user (Settings → Connected modules → "
                       "Tasks, Calendar or a file/CalDAV server)")
    return Ctx(user_id, r.backend, r.kind, r.default_list)


async def for_principal(p: Principal) -> Ctx:
    return await for_user(p.user_id)


async def available(user_id: str) -> bool:
    try:
        return (await resolve.resolve(user_id)).backend is not None
    except ApiError:
        return False


# ── lists ───────────────────────────────────────────────────────────────────

def match_list(lists: List[TaskList], name: str) -> Optional[TaskList]:
    f = fold(name).lstrip("#@+")
    if not f:
        return None
    exact = [tl for tl in lists if fold(tl.name) == f]
    if exact:
        return exact[0]
    pref = [tl for tl in lists if fold(tl.name).startswith(f)]
    return pref[0] if len(pref) == 1 else None


async def default_list(ctx: Ctx, lists: Optional[List[TaskList]] = None) -> TaskList:
    lists = lists if lists is not None else await ctx.backend.lists()
    writable = [tl for tl in lists if not tl.readonly]
    if ctx.default_list:
        hit = match_list(writable, ctx.default_list)
        if hit:
            return hit
    own = [tl for tl in writable if not tl.shared]
    for n in DEFAULT_NAMES:
        hit = next((tl for tl in own if fold(tl.name) == fold(n)), None)
        if hit:
            return hit
    if own:
        return own[0]
    if writable:
        return writable[0]
    return await ctx.backend.create_list(_inst.getenv("TASKS_DEFAULT_LIST_NAME", "Inbox"))


async def all_tasks(ctx: Ctx, lists: Optional[List[TaskList]] = None) -> Tuple[List[TaskList], List[Task]]:
    lists = lists if lists is not None else await ctx.backend.lists()
    results = await asyncio.gather(*(ctx.backend.tasks(tl.id) for tl in lists), return_exceptions=True)
    out: List[Task] = []
    for tl, res in zip(lists, results):
        if isinstance(res, list):
            out += shared.attribute(tl, res)
    return lists, out


async def find_by_ref(ctx: Ctx, ref: str) -> Optional[Task]:
    ref = str(ref or "").strip().strip("[]").lower()
    if not ref:
        return None
    _, tasks = await all_tasks(ctx)
    for t in tasks:
        if t.ref == ref or t.id == ref:
            return t
    return None


# ── writes ──────────────────────────────────────────────────────────────────

async def create(ctx: Ctx, list_id: Optional[str], raw: Dict[str, Any]) -> Task:
    tz = home_tz()
    uid = raw.get("uid")
    if uid is not None and (not isinstance(uid, str) or not _UID_RE.match(uid)):
        raise ApiError(422, "tasks.invalid", "uid: 8–200 characters A-Z a-z 0-9 . _ @ -")
    ch = clean_changes(raw, tz, create=True)
    if not list_id:
        list_id = (await default_list(ctx)).id
    if ch.get("project_id"):
        await _check_project(ctx, list_id, ch["project_id"])
    # a client-made uid (the phone creates tasks offline, subtasks point at it)
    # also makes a retried create idempotent: the same uid is the same task
    if ch.get("assigned_to"):
        await shared.check_assignee(ctx, list_id, ch["assigned_to"])
    t = Task(id="", list_id=list_id, title=ch.pop("title"), uid=uid or "")
    for k, v in ch.items():
        setattr(t, k, v)
    if _attributes(ctx):
        t.created_by = ctx.user_id
    if t.done:
        t.completed_at = format_when(datetime.now(tz), tz)
        if _attributes(ctx):
            t.completed_by = ctx.user_id
    made = await ctx.backend.create(list_id, t)
    warmcache.invalidate()          # SPEC §224
    if _attributes(ctx):
        await shared.after_write(ctx, list_id, None, made)
    return made


async def _check_project(ctx: Ctx, list_id: str, project_id: str) -> None:
    """A task may point only at a project its owner can see. The task stays
    personal: this is an attribute, not a share, so a task of a list shared
    with somebody (which that person would read) cannot carry one."""
    from ..items import projects
    if shared.is_shared(await shared.list_info(ctx, list_id)):
        raise ApiError(422, "tasks.project_shared_list",
                       "a task of a shared list cannot belong to a project: it would stop being personal")
    await projects.require_visible(ctx.user_id, project_id)


def _attributes(ctx: Ctx) -> bool:
    """Who did what is recorded where lists can be shared (CalDAV)."""
    return bool(getattr(ctx.backend.capabilities, "sharing", False))


async def update(ctx: Ctx, list_id: str, task_id: str, raw: Dict[str, Any],
                 if_match: Optional[str] = None) -> Task:
    """Partial update. `done: true` on a recurring task moves it to its next
    occurrence instead (open, new due; the series ends → really done)."""
    tz = home_tz()
    ch = clean_changes(raw, tz, create=False)
    if not ch:
        raise ApiError(422, "tasks.invalid", "nothing to update")
    attrib = _attributes(ctx)
    if ch.get("assigned_to"):
        await shared.check_assignee(ctx, list_id, ch["assigned_to"])
    if ch.get("project_id"):
        await _check_project(ctx, list_id, ch["project_id"])
    cur: Optional[Task] = None
    # the task before: for recurring completion, and for what the other
    # members of a shared list hear about (completed / assigned)
    if ch.get("done") is True or (attrib and "assigned_to" in ch):
        cur = await ctx.backend.get(list_id, task_id)
    completed = False
    if ch.get("done") is True and cur is not None:
        completed = not cur.done
        rule = ch.get("rrule", cur.rrule)
        due_s = ch.get("due", cur.due)
        if rule and due_s and not cur.done:
            nxt = recur.next_due(parse_when(due_s, tz), rule, after=datetime.now(tz).date())
            if nxt is not None:
                ch.pop("done")
                ch["due"] = format_when(nxt, tz)
                ch["rrule"] = recur.advance_rule(rule)
                if cur.start and "start" not in ch:
                    st = parse_when(cur.start, tz)
                    delta = _as_date(nxt) - _as_date(parse_when(due_s, tz))
                    ch["start"] = format_when(st + delta, tz) if st is not None else None
    if attrib and "done" in ch:
        ch["completed_by"] = ctx.user_id if ch["done"] else None
    out = await ctx.backend.update(list_id, task_id, ch, if_match)
    warmcache.invalidate()
    if attrib and cur is not None:
        await shared.after_write(ctx, list_id, cur, out, completed=completed)
    return out


def _as_date(w) -> date:
    return w.date() if isinstance(w, datetime) else w


async def create_for(user_id: str, title: str, **fields: Any) -> Task:
    """For other modules (ERI Health, agents): a task in `user_id`'s store.
    `list_name` picks a list by name (else the default list)."""
    ctx = await for_user(user_id)
    list_id = None
    name = fields.pop("list_name", None)
    if name:
        hit = match_list(await ctx.backend.lists(), name)
        list_id = hit.id if hit else None
    return await create(ctx, list_id, {"title": title, **fields})


# ── views ───────────────────────────────────────────────────────────────────

def due_key(t: Task, tz) -> Optional[datetime]:
    w = parse_when(t.due, tz) if t.due else None
    if w is None:
        return None
    if isinstance(w, datetime):
        return w
    return datetime(w.year, w.month, w.day, 23, 59, tzinfo=tz)


def is_overdue(t: Task, now: datetime, tz) -> bool:
    w = parse_when(t.due, tz) if t.due else None
    if w is None or t.done:
        return False
    if isinstance(w, datetime):
        return w < now
    return w < now.date()


def mine_to_do(t: Task, user_id: str) -> bool:
    """Not somebody else's job: unassigned, or assigned to `user_id`."""
    return not t.assigned_to or t.assigned_to == user_id


async def summary(user_id: str, now: Optional[datetime] = None) -> Dict[str, Any]:
    """`{overdue, due_soon, open_count, assigned_to_me}` in the shape the brief
    already reads from eri-brain-api's `/v1/today` (title, due_date). Tasks of a
    shared list assigned to somebody else are theirs, not in this brief;
    `assigned_to_me` lists the open tasks others assigned to `user_id` on
    shared lists (§36.9)."""
    tz = home_tz()
    now = now or datetime.now(tz)
    ctx = await for_user(user_id)
    lists, tasks = await all_tasks(ctx)
    by_id = {tl.id: tl for tl in lists}
    open_ = [t for t in tasks if not t.done and mine_to_do(t, user_id)]
    soon_end = now + timedelta(days=7)
    overdue = sorted((t for t in open_ if is_overdue(t, now, tz)), key=lambda t: due_key(t, tz))
    soon = sorted((t for t in open_ if not is_overdue(t, now, tz) and due_key(t, tz)
                   and due_key(t, tz) <= soon_end), key=lambda t: due_key(t, tz))
    far = datetime(9999, 1, 1, tzinfo=tz)
    assigned = sorted((t for t in open_ if t.assigned_to == user_id and shared.is_shared(by_id.get(t.list_id))),
                      key=lambda t: due_key(t, tz) or far)

    def row(t: Task) -> Dict[str, Any]:
        return {"title": t.title, "due_date": (t.due or "")[:16].replace("T", " "), "ref": t.ref}

    async def arow(t: Task) -> Dict[str, Any]:
        tl = by_id.get(t.list_id)
        return {**row(t), "list": tl.name if tl else "",
                "by": await shared.display_name(t.created_by) if t.created_by and t.created_by != user_id else ""}
    return {"overdue": [row(t) for t in overdue], "due_soon": [row(t) for t in soon],
            "open_count": len(open_), "assigned_to_me": [await arow(t) for t in assigned[:10]]}
