# SPDX-License-Identifier: MPL-2.0
"""Vikunja adapter: an optional task store per person (ADR 0001).

`DirectVikunja(url, token)`: the person's own API token (connector `tasks`,
`backend = vikunja`, fields `vikunja_url` / `vikunja_token`). Full model:
labels, subtasks, reminders, repeat. It is also the source of the one-shot
migration to CalDAV (`tasks/migrate.py`). The install's single legacy account
behind eri-brain-api (`Mem0Vikunja`) was removed on 2026-10-13.

Mapping notes (lossy where Vikunja has no equivalent): no "all day" in
Vikunja — a due at local midnight reads back as a day; priority 4–5 read as
high (3); repeat: DAILY/WEEKLY(+INTERVAL) ↔ `repeat_after`, MONTHLY ↔
`repeat_mode=1`, BYDAY and the rest are dropped; descriptions are HTML in
Vikunja and plain text here.
"""
from __future__ import annotations

import hashlib
import html
import os
import re
from datetime import date, datetime, time
from typing import Any, Dict, List, Optional, Protocol
from zoneinfo import ZoneInfo

import httpx

from .. import http
from ..errors import ApiError
from .backend import Capabilities, ConflictError, Share, unsupported
from .registry import BuildCtx, StoreSpec
from .model import Reminder, Task, TaskList, apply_changes, format_when, parse_when

TIMEOUT_S = 20.0
NULL_DATE = "0001-01-01T00:00:00Z"
_TAG_RE = re.compile(r"<[^>]+>")


# ── clients ─────────────────────────────────────────────────────────────────

class VikunjaClient(Protocol):
    full: bool

    async def projects(self) -> List[dict]: ...
    async def all_tasks(self) -> List[dict]: ...
    async def get(self, task_id: int) -> dict: ...
    async def create(self, project_id: int, body: dict) -> dict: ...
    async def update(self, task_id: int, body: dict) -> dict: ...
    async def delete(self, task_id: int) -> None: ...
    async def create_project(self, title: str, hex_color: str = "") -> dict: ...
    async def update_project(self, project_id: int, body: dict) -> dict: ...


def _err(r: httpx.Response) -> ApiError:
    if r.status_code == 404:
        return ApiError(404, "tasks.not_found", "not found in Vikunja")
    if r.status_code in (401, 403):
        return ApiError(502, "tasks.provider_error", "Vikunja refused the credentials")
    return ApiError(502, "tasks.provider_error", f"Vikunja answered HTTP {r.status_code}")


class DirectVikunja:
    full = True

    def __init__(self, url: str, token: str):
        self.base = url.rstrip("/") + "/api/v1"
        self._h = {"Authorization": f"Bearer {token}"}

    async def _req(self, method: str, path: str, **kw) -> Any:
        try:
            r = await http.client().request(method, self.base + path, headers=self._h,
                                            timeout=TIMEOUT_S, **kw)
        except httpx.TimeoutException:
            raise ApiError(504, "tasks.timeout", "Vikunja did not answer in time")
        except httpx.HTTPError as e:
            raise ApiError(502, "tasks.provider_error", f"Vikunja unreachable ({type(e).__name__})")
        if r.status_code >= 400:
            raise _err(r)
        try:
            return r.json()
        except ValueError:
            return {}

    async def projects(self) -> List[dict]:
        d = await self._req("GET", "/projects", params={"per_page": 200})
        return d if isinstance(d, list) else []

    async def all_tasks(self) -> List[dict]:
        out: List[dict] = []
        for page in range(1, 51):
            d = await self._req("GET", "/tasks", params={"per_page": 200, "page": page})
            if not isinstance(d, list) or not d:
                break
            out += d
            if len(d) < 200:
                break
        return out

    async def get(self, task_id: int) -> dict:
        return await self._req("GET", f"/tasks/{task_id}")

    async def create(self, project_id: int, body: dict) -> dict:
        return await self._req("PUT", f"/projects/{project_id}/tasks", json=body)

    async def update(self, task_id: int, body: dict) -> dict:
        return await self._req("POST", f"/tasks/{task_id}", json=body)

    async def delete(self, task_id: int) -> None:
        await self._req("DELETE", f"/tasks/{task_id}")

    async def create_project(self, title: str, hex_color: str = "") -> dict:
        return await self._req("PUT", "/projects", json={"title": title, "hex_color": hex_color})

    async def update_project(self, project_id: int, body: dict) -> dict:
        cur = await self._req("GET", f"/projects/{project_id}")
        return await self._req("POST", f"/projects/{project_id}", json={**cur, **body})

    # labels and relations: only with a person's own token
    async def labels(self) -> List[dict]:
        d = await self._req("GET", "/labels", params={"per_page": 500})
        return d if isinstance(d, list) else []

    async def create_label(self, title: str) -> dict:
        return await self._req("PUT", "/labels", json={"title": title})

    async def add_label(self, task_id: int, label_id: int) -> None:
        await self._req("PUT", f"/tasks/{task_id}/labels", json={"label_id": label_id})

    async def remove_label(self, task_id: int, label_id: int) -> None:
        await self._req("DELETE", f"/tasks/{task_id}/labels/{label_id}")

    async def add_parent(self, task_id: int, parent_id: int) -> None:
        await self._req("PUT", f"/tasks/{parent_id}/relations",
                        json={"other_task_id": task_id, "relation_kind": "subtask"})

    async def remove_parent(self, task_id: int, parent_id: int) -> None:
        await self._req("DELETE", f"/tasks/{parent_id}/relations/subtask/{task_id}")


# ── mapping ─────────────────────────────────────────────────────────────────

def html_to_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</p\s*>", "\n", s)
    return html.unescape(_TAG_RE.sub("", s)).strip()


def text_to_html(s: str) -> str:
    return "".join(f"<p>{html.escape(line)}</p>" for line in s.split("\n")) if s else ""


def rrule_from(repeat_after: int, repeat_mode: int) -> Optional[str]:
    if repeat_mode == 1:
        return "FREQ=MONTHLY"
    ra = int(repeat_after or 0)
    if ra <= 0:
        return None
    day = 86400
    if ra % (365 * day) == 0:
        n = ra // (365 * day)
        return "FREQ=YEARLY" + (f";INTERVAL={n}" if n > 1 else "")
    if ra % (7 * day) == 0:
        n = ra // (7 * day)
        return "FREQ=WEEKLY" + (f";INTERVAL={n}" if n > 1 else "")
    n = max(1, ra // day)
    return "FREQ=DAILY" + (f";INTERVAL={n}" if n > 1 else "")


def repeat_from(rrule: Optional[str]) -> Dict[str, int]:
    if not rrule:
        return {"repeat_after": 0, "repeat_mode": 0}
    parts = dict(p.split("=", 1) for p in rrule.split(";") if "=" in p)
    n = int(parts.get("INTERVAL", "1")) if parts.get("INTERVAL", "1").isdigit() else 1
    freq = parts.get("FREQ")
    if freq == "MONTHLY":
        return {"repeat_after": 0, "repeat_mode": 1}
    days = {"DAILY": 1, "WEEKLY": 7, "YEARLY": 365}.get(freq or "", 1)
    return {"repeat_after": days * n * 86400, "repeat_mode": 0}


def _vdate(v: Any, tz: ZoneInfo):
    if not v or str(v).startswith("0001-"):
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    loc = dt.astimezone(tz)
    return loc.date() if loc.time() == time(0, 0) else loc


def _out_date(value: Optional[str], tz: ZoneInfo) -> str:
    w = parse_when(value, tz) if value else None
    if w is None:
        return NULL_DATE
    if isinstance(w, date) and not isinstance(w, datetime):
        w = datetime.combine(w, time(0, 0), tzinfo=tz)
    return w.isoformat()


def to_task(t: dict, tz: ZoneInfo) -> Task:
    rel = (t.get("related_tasks") or {}) if isinstance(t.get("related_tasks"), dict) else {}
    parents = rel.get("parenttask") or []
    reminders = []
    for r in t.get("reminders") or []:
        if not isinstance(r, dict):
            continue
        if r.get("relative_to") == "due_date" and r.get("relative_period") is not None:
            reminders.append(Reminder(before_min=-int(r["relative_period"]) // 60))
        elif r.get("reminder"):
            w = _vdate(r["reminder"], tz)
            if isinstance(w, datetime):
                reminders.append(Reminder(at=format_when(w, tz)))
    pr = int(t.get("priority") or 0)
    done_at = t.get("done_at")
    return Task(
        id=str(t.get("id")), list_id=str(t.get("project_id")), uid=str(t.get("id")),
        title=(t.get("title") or "").strip(), notes=html_to_text(t.get("description") or ""),
        done=bool(t.get("done")),
        completed_at=None if not done_at or str(done_at).startswith("0001-") else str(done_at),
        due=format_when(_vdate(t.get("due_date"), tz), tz),
        start=format_when(_vdate(t.get("start_date"), tz), tz),
        priority=min(3, max(0, pr)),
        labels=[lb.get("title") for lb in (t.get("labels") or []) if isinstance(lb, dict) and lb.get("title")],
        parent_uid=str(parents[0].get("id")) if parents and isinstance(parents[0], dict) else None,
        rrule=rrule_from(int(t.get("repeat_after") or 0), int(t.get("repeat_mode") or 0)),
        reminders=reminders,
        position=int(t["position"]) if isinstance(t.get("position"), (int, float)) else None,
        etag=str(t.get("updated") or "") or None,
        created=t.get("created"), modified=t.get("updated"))


def _body(task: Task, tz: ZoneInfo) -> Dict[str, Any]:
    reminders = []
    for r in task.reminders:
        if r.before_min is not None:
            reminders.append({"relative_to": "due_date", "relative_period": -int(r.before_min) * 60})
        elif r.at:
            reminders.append({"reminder": parse_when(r.at, tz).isoformat()})
    return {"title": task.title, "description": text_to_html(task.notes), "done": task.done,
            "due_date": _out_date(task.due, tz), "start_date": _out_date(task.start, tz),
            "priority": task.priority, "reminders": reminders,
            **repeat_from(task.rrule),
            **({"position": task.position} if task.position is not None else {})}


def _ctag(tasks: List[dict]) -> str:
    raw = "|".join(f"{t.get('id')}:{t.get('updated')}" for t in sorted(tasks, key=lambda x: x.get("id") or 0))
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _int(v: str, what: str) -> int:
    if not str(v).isdigit():
        raise ApiError(404, "tasks.not_found", f"{what} not found")
    return int(v)


# ── adapter ─────────────────────────────────────────────────────────────────

class VikunjaBackend:
    name = "vikunja"

    def __init__(self, client: VikunjaClient, tz: ZoneInfo):
        self.c = client
        self.tz = tz
        full = bool(getattr(client, "full", False))
        self.capabilities = Capabilities(sharing=False, subtasks=full, recurrence=full,
                                         reminders=full, labels=full, positions=full)

    async def lists(self) -> List[TaskList]:
        projs = [p for p in await self.c.projects() if not p.get("is_archived")]
        tasks = await self.c.all_tasks()
        out = []
        for p in projs:
            mine = [t for t in tasks if t.get("project_id") == p.get("id")]
            color = (p.get("hex_color") or "").strip()
            out.append(TaskList(id=str(p.get("id")), name=p.get("title") or "", ctag=_ctag(mine),
                                color=f"#{color}" if color and not color.startswith("#") else (color or None)))
        return out

    async def create_list(self, name: str, color: Optional[str] = None) -> TaskList:
        p = await self.c.create_project(name, (color or "").lstrip("#"))
        return TaskList(id=str(p.get("id")), name=p.get("title") or name, color=color)

    async def update_list(self, list_id: str, *, name: Optional[str] = None,
                          color: Optional[str] = None) -> TaskList:
        body: Dict[str, Any] = {}
        if name:
            body["title"] = name
        if color:
            body["hex_color"] = color.lstrip("#")
        p = await self.c.update_project(_int(list_id, "list"), body)
        return TaskList(id=list_id, name=p.get("title") or name or "", color=color)

    async def tasks(self, list_id: str) -> List[Task]:
        pid = _int(list_id, "list")
        return [to_task(t, self.tz) for t in await self.c.all_tasks() if t.get("project_id") == pid]

    async def get(self, list_id: str, task_id: str) -> Task:
        t = to_task(await self.c.get(_int(task_id, "task")), self.tz)
        if t.list_id != list_id:
            raise ApiError(404, "tasks.not_found", "task not found")
        return t

    async def _sync_extras(self, tid: int, old: Optional[Task], new: Task) -> None:
        c = self.c
        if not getattr(c, "full", False):
            return
        if old is None or set(map(str.casefold, old.labels)) != set(map(str.casefold, new.labels)):
            have = {lb.get("title", "").casefold(): lb for lb in await c.labels()}   # type: ignore[attr-defined]
            want = {x.casefold(): x for x in new.labels}
            cur = {x.casefold() for x in (old.labels if old else [])}
            for key, title in want.items():
                if key not in cur:
                    lb = have.get(key) or await c.create_label(title)                # type: ignore[attr-defined]
                    await c.add_label(tid, int(lb["id"]))                            # type: ignore[attr-defined]
            for key in cur - set(want):
                if key in have:
                    await c.remove_label(tid, int(have[key]["id"]))                  # type: ignore[attr-defined]
        if (old.parent_uid if old else None) != new.parent_uid:
            if old and old.parent_uid and old.parent_uid.isdigit():
                await c.remove_parent(tid, int(old.parent_uid))                       # type: ignore[attr-defined]
            if new.parent_uid and new.parent_uid.isdigit():
                await c.add_parent(tid, int(new.parent_uid))                          # type: ignore[attr-defined]

    async def create(self, list_id: str, task: Task) -> Task:
        pid = _int(list_id, "list")
        made = await self.c.create(pid, _body(task, self.tz))
        tid = int(made.get("id"))
        if task.labels or task.parent_uid:
            await self._sync_extras(tid, None, task)
            made = await self.c.get(tid) if self.c.full else made
        return to_task(made, self.tz)

    async def update(self, list_id: str, task_id: str, changes: Dict[str, Any],
                     if_match: Optional[str] = None) -> Task:
        tid = _int(task_id, "task")
        cur = await self.get(list_id, task_id)
        if if_match and if_match.strip('"') != (cur.etag or ""):
            raise ConflictError(cur)
        new = apply_changes(cur, changes)
        raw = await self.c.get(tid) if self.c.full else {}
        made = await self.c.update(tid, {**raw, **_body(new, self.tz)} if raw else _body(new, self.tz))
        if {"labels", "parent_uid"} & set(changes):
            await self._sync_extras(tid, cur, new)
            made = await self.c.get(tid) if self.c.full else made
        return to_task(made if isinstance(made, dict) and made.get("id") else await self.c.get(tid), self.tz)

    async def delete(self, list_id: str, task_id: str, if_match: Optional[str] = None) -> None:
        tid = _int(task_id, "task")
        try:
            cur = await self.get(list_id, task_id)
        except ApiError as e:
            if e.status_code == 404:
                return
            raise
        if if_match and if_match.strip('"') != (cur.etag or ""):
            raise ConflictError(cur)
        await self.c.delete(tid)

    async def shares(self, list_id: str) -> List[Share]:
        return []

    async def share(self, list_id: str, principal: str, write: bool) -> None:
        raise unsupported("sharing lists (move them to CalDAV)")

    async def unshare(self, list_id: str, principal: str) -> None:
        raise unsupported("sharing lists (move them to CalDAV)")


# ── registration (registry.py): the reference for a new store ───────────────

async def _build(ctx: BuildCtx) -> Optional[VikunjaBackend]:
    """Their own Vikunja from the `tasks` connector; no token -> not linked
    (never a fallback to CalDAV)."""
    url = str(ctx.cfg.get("vikunja_url") or os.getenv("VIKUNJA_URL") or "").strip()
    token = str(ctx.cfg.get("vikunja_token") or "").strip()
    if not (url and token):
        return None
    return VikunjaBackend(DirectVikunja(url, token), ctx.tz)


STORE = StoreSpec("vikunja", "Vikunja", _build, order=10)
