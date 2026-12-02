# SPDX-License-Identifier: AGPL-3.0-only
"""The union of a person's tasks and tickets, as `Item` rows.

    {id: "task:<ref>" | "ticket:<tk_id>", type, title, description,
     project: {id, key, name, space_id, capabilities} | null, project_missing?,
     due, status: {category, name}, assignee, priority, labels, updated,
     list_id/ref/etag/rrule (tasks), key/space_id/space_name/deep_link (tickets)}

Read only, and it never widens either side: tasks are the caller's own store,
tickets come from mem0-api AS the caller (its membership rules decide)."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from ..dates import tz as home_tz
from ..errors import ApiError
from ..tasks import service
from ..tasks.model import Task, parse_when
from ..tickets import client as tclient
from . import projects as pj

log = logging.getLogger("brain-assist.items")

TYPES = ("task", "ticket")
STATUSES = ("open", "done", "all")
LIMIT_DEFAULT, LIMIT_MAX = 200, 500
_PRIO_TASK = {0: "none", 1: "low", 2: "medium", 3: "high"}
_PRIO_RANK = {"urgent": 4, "high": 3, "medium": 2, "low": 1, "none": 0}
_AS_OPEN = {"backlog", "unstarted"}          # not begun: «open»; started/review/done/cancelled pass through
_RANGE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.\.(\d{4}-\d{2}-\d{2})$")
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TICKET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


# ── filters ─────────────────────────────────────────────────────────────────

def parse_due(spec: Optional[str]) -> Optional[Tuple[str, Any]]:
    """`today|overdue|week|none|YYYY-MM-DD|YYYY-MM-DD..YYYY-MM-DD` → (kind, arg)."""
    v = (spec or "").strip().lower()
    if not v:
        return None
    if v in ("today", "overdue", "week", "none"):
        return v, None
    if _DAY_RE.match(v):
        return "range", (v, v)
    m = _RANGE_RE.match(v)
    if m and m.group(1) <= m.group(2):
        return "range", (m.group(1), m.group(2))
    raise ApiError(422, "items.bad_due", "due: today, overdue, week, none, a day, or day..day")


def due_day(value: Optional[str], tz) -> Optional[date]:
    """The calendar day of a due value (a day, or a time read in the home zone)."""
    if not value:
        return None
    try:
        w = parse_when(str(value), tz)
    except ApiError:
        return None
    if isinstance(w, datetime):
        return w.astimezone(tz).date()
    return w


def due_matches(day: Optional[date], done: bool, spec: Optional[Tuple[str, Any]], today: date) -> bool:
    """Same rule as `service.is_overdue`: a due DAY is overdue from the next day on."""
    if spec is None:
        return True
    kind, arg = spec
    if kind == "none":
        return day is None
    if day is None:
        return False
    if kind == "overdue":
        return day < today and not done
    if kind == "today":
        return day == today
    if kind == "week":
        return today <= day <= today + timedelta(days=7)
    lo, hi = arg
    return lo <= day.isoformat() <= hi


def assignee_matches(assignee: Optional[str], want: str, uid: str, *, task: bool) -> bool:
    """`me`, `none`, or a user id. A task without assignee is the caller's own
    (personal store), so it matches `me` as well as `none`; a ticket needs to
    be assigned to match `me`."""
    w = (want or "").strip().lower()
    if not w:
        return True
    if w == "none":
        return not assignee
    if w == "me":
        return assignee == uid or (task and not assignee)
    return assignee == w


# ── rows ────────────────────────────────────────────────────────────────────

def _project_ref(pid: Optional[str], known: Dict[str, Dict[str, Any]], complete: bool
                 ) -> Tuple[Optional[Dict[str, Any]], bool]:
    """`(project, missing)`: missing only when ALL spaces answered and the
    project is not there (a space that did not answer proves nothing)."""
    if not pid:
        return None, False
    p = known.get(pid)
    if p is None:
        return None, complete
    return {"id": p["id"], "key": p.get("key"), "name": p.get("name"), "space_id": p["space_id"],
            "capabilities": p.get("capabilities") or {"tasks": True, "tickets": False}}, False


def task_item(t: Task, known: Dict[str, Dict[str, Any]], complete: bool, tz) -> Dict[str, Any]:
    proj, missing = _project_ref(t.project_id, known, complete)
    row = {"id": f"task:{t.ref}", "type": "task", "title": t.title, "description": t.notes or "",
           "project": proj, "due": t.due,
           "status": {"category": "done" if t.done else "open", "name": "done" if t.done else "open"},
           "assignee": t.assigned_to, "priority": _PRIO_TASK.get(t.priority, "none"),
           "labels": list(t.labels), "updated": t.modified or t.created,
           "ref": t.ref, "task_id": t.id, "list_id": t.list_id, "etag": t.etag, "rrule": t.rrule}
    if missing:
        row["project_missing"] = True
    return row


def ticket_item(t: Dict[str, Any], space: Dict[str, Any], known: Dict[str, Dict[str, Any]],
                complete: bool) -> Dict[str, Any]:
    sid = str(space.get("id") or "")
    pid = (t.get("project") or {}).get("id") or t.get("project_id")
    proj, _ = _project_ref(pid, known, complete)
    if proj is None and pid:                          # the ticket itself proves the project exists
        pr = t.get("project") or {}
        proj = {"id": pid, "key": pr.get("key"), "name": None, "space_id": sid,
                "capabilities": {"tasks": True, "tickets": True}}
    cat = str(t.get("status_category") or "")
    return {"id": f"ticket:{t.get('id')}", "type": "ticket", "title": t.get("title") or "",
            "description": t.get("body") or "", "project": proj, "due": t.get("due"),
            "status": {"category": "open" if cat in _AS_OPEN or not cat else cat,
                       "name": t.get("status") or cat},
            "assignee": t.get("assignee"), "priority": t.get("priority") or "none",
            "labels": list(t.get("labels") or []), "updated": t.get("updated_at"),
            "key": t.get("key"), "space_id": sid, "space_name": space.get("name") or "",
            "ticket_type": t.get("type"), "trust": t.get("trust"),
            "deep_link": f"brain://work/{sid}/tickets/{t.get('id')}"}


def sort_key(row: Dict[str, Any], tz) -> Tuple:
    d = due_day(row.get("due"), tz)
    return (d is None, d or date.max, -_PRIO_RANK.get(str(row.get("priority")), 0),
            _neg(str(row.get("updated") or "")), row["id"])


def _neg(s: str) -> Tuple:
    return tuple(-ord(c) for c in s)


# ── the union ───────────────────────────────────────────────────────────────

async def _tickets(uid: str, spaces: List[Dict[str, Any]], known: Dict[str, Dict[str, Any]],
                   complete: bool, *, project: Optional[Dict[str, Any]], status: str, assignee: str,
                   q: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    work = [s for s in spaces if s.get("kind") == "work"]
    if project is not None:
        if not (project.get("capabilities") or {}).get("tickets"):
            return [], []                              # a base project has only tasks
        work = [s for s in work if s["id"] == project["space_id"]]

    async def one(s: Dict[str, Any]):
        params: Dict[str, Any] = {"limit": 200}
        if project is not None:
            params["project"] = project["id"]
        if status == "open":
            params["open"] = True
        elif status == "done":
            params["category"] = "done"
        if assignee in ("me", "none"):
            params["assignee"] = assignee
        elif assignee and _USER_RE.match(assignee):
            params["assignee"] = assignee
        if q:
            params["q"] = q
        d = await tclient.call("GET", tclient.space_path(s["id"], "tickets"), as_user=uid, via="eri",
                               params=params, timeout=10.0)
        return [ticket_item(t, s, known, complete) for t in (d or {}).get("tickets") or []
                if isinstance(t, dict) and _TICKET_ID_RE.match(str(t.get("id") or ""))]

    res = await asyncio.gather(*(one(s) for s in work), return_exceptions=True)
    rows: List[Dict[str, Any]] = []
    partial: List[Dict[str, str]] = []
    for s, r in zip(work, res):
        if isinstance(r, list):
            rows += r
        else:
            partial.append({"space_id": s["id"], "error": getattr(r, "code", type(r).__name__)})
    return rows, partial


async def build(uid: str, *, type_: Optional[str] = None, project: str = "", due: str = "",
                assignee: str = "", status: str = "open", q: str = "",
                limit: int = LIMIT_DEFAULT, now: Optional[datetime] = None) -> Dict[str, Any]:
    if type_ and type_ not in TYPES:
        raise ApiError(422, "items.bad_type", "type: task or ticket")
    if status not in STATUSES:
        raise ApiError(422, "items.bad_status", "status: open, done or all")
    spec = parse_due(due)
    assignee = (assignee or "").strip().lower()
    if assignee and assignee not in ("me", "none") and not _USER_RE.match(assignee):
        raise ApiError(422, "items.bad_assignee", "assignee: me, none or a user id")
    q = " ".join((q or "").split())[:200]
    limit = max(1, min(int(limit), LIMIT_MAX))
    tz = home_tz()
    now = now or datetime.now(tz)
    today = now.astimezone(tz).date()
    project = (project or "").strip()

    # tasks first: only they need no network beyond the person's own store
    want_tasks = type_ in (None, "task")
    want_tickets = type_ in (None, "ticket")
    tasks: List[Task] = []
    tasks_available = True
    if want_tasks:
        try:
            ctx = await service.for_user(uid)
            _, tasks = await service.all_tasks(ctx)
        except ApiError as e:
            if e.code != "tasks.not_configured":
                log.info("items tasks of %s: %s", uid, e.code)
            tasks, tasks_available = [], False
    spaces: List[Dict[str, Any]] = []
    known: Dict[str, Dict[str, Any]] = {}
    complete = False
    need_spaces = want_tickets or bool(project) or any(t.project_id for t in tasks)
    if need_spaces:
        spaces = await pj.spaces_of(uid) or []
        known, failed = await pj.visible(uid, spaces)
        complete = not failed and bool(spaces)
    sel: Optional[Dict[str, Any]] = None
    if project:
        sel = known.get(project) or next((p for p in known.values()
                                          if (p.get("key") or "").lower() == project.lower()), None)
        if sel is None:
            if not complete:
                raise ApiError(503, "items.projects_unavailable", "projects cannot be read right now")
            raise ApiError(404, "items.project_not_found", "that project does not exist or you cannot see it")

    rows: List[Dict[str, Any]] = []
    for t in tasks:
        if t.parent_uid:                               # a sub-task is part of its parent
            continue
        if status != "all" and t.done != (status == "done"):
            continue
        if sel is not None and t.project_id != sel["id"]:
            continue
        if not due_matches(due_day(t.due, tz), t.done, spec, today):
            continue
        if not assignee_matches(t.assigned_to, assignee, uid, task=True):
            continue
        if q and q.casefold() not in f"{t.title} {t.notes}".casefold():
            continue
        rows.append(task_item(t, known, complete, tz))
    partial: List[Dict[str, str]] = []
    if want_tickets:
        trows, partial = await _tickets(uid, spaces, known, complete, project=sel, status=status,
                                        assignee=assignee, q=q)
        for r in trows:
            # the server filtered too; asking twice costs nothing and a sloppy upstream widens nothing
            if sel is not None and (r["project"] or {}).get("id") != sel["id"]:
                continue
            if q and q.casefold() not in f"{r['title']} {r['description']} {r.get('key') or ''}".casefold():
                continue
            if due_matches(due_day(r["due"], tz), r["status"]["category"] in ("done", "cancelled"),
                           spec, today) and assignee_matches(r["assignee"], assignee, uid, task=False):
                rows.append(r)
    rows.sort(key=lambda r: sort_key(r, tz))
    total = len(rows)
    return {"items": rows[:limit], "total": total, "truncated": total > limit,
            "partial": partial, "tasks_available": tasks_available,
            "now": now.isoformat(timespec="seconds")}
