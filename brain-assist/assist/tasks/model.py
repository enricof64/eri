# SPDX-License-Identifier: AGPL-3.0-only
"""The task model every adapter speaks, and its JSON form (SPEC §36.2).

Dates travel as strings so that "all day" and "at a time" never get mixed up:
- `due`/`start`: `YYYY-MM-DD` (a day, no time) or an ISO datetime WITH offset
  (`2026-10-17T18:00:00+02:00`); a naive datetime is read in the server's
  zone (`ASSIST_TZ`).
- `completed_at`, `created`, `modified`: ISO datetimes in UTC (`…Z`).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from ..errors import ApiError

PRIORITIES = (0, 1, 2, 3)          # none, low, medium, high
TITLE_MAX = 500
NOTES_MAX = 20_000
LABELS_MAX = 20
LABEL_MAX = 60
REMINDERS_MAX = 10
RRULE_MAX = 200
_RRULE_RE = re.compile(r"^FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;[A-Z]+=[A-Z0-9,+\-:]+)*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class Reminder:
    """Exactly one of `at` (absolute, ISO with offset/Z) or `before_min`
    (minutes before `due`; negative = after)."""
    at: Optional[str] = None
    before_min: Optional[int] = None

    def to_json(self) -> Dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass
class TaskList:
    id: str
    name: str
    color: Optional[str] = None
    ctag: Optional[str] = None
    readonly: bool = False
    shared: bool = False           # shared with me by someone else
    owner: Optional[str] = None    # display name of the owner when shared with me
    shared_out: bool = False       # I shared it with somebody
    # shared lists (§36.9): the same list seen from every member's home has
    # the same `key`; `members` and `notify` are filled by tasks/shared.py
    key: Optional[str] = None
    members: List[Dict[str, Any]] = field(default_factory=list)
    notify: bool = False
    # internal (never sent): the owner's task-server account and the
    # collection name in the OWNER's home (a sharee sees `<base>_shared_by_<owner>`)
    owner_principal: Optional[str] = None
    base_uri: Optional[str] = None

    def to_json(self) -> Dict[str, Any]:
        d = asdict(self)
        d.pop("owner_principal", None)
        d.pop("base_uri", None)
        return d


@dataclass
class Task:
    id: str                         # adapter id, addressable inside the list
    list_id: str
    title: str
    uid: str = ""                   # iCalendar UID (RELATED-TO points here)
    notes: str = ""
    done: bool = False
    completed_at: Optional[str] = None
    due: Optional[str] = None
    start: Optional[str] = None
    priority: int = 0
    labels: List[str] = field(default_factory=list)
    parent_uid: Optional[str] = None
    rrule: Optional[str] = None
    reminders: List[Reminder] = field(default_factory=list)
    position: Optional[int] = None
    etag: Optional[str] = None
    created: Optional[str] = None
    modified: Optional[str] = None
    # who did what (§36.9), Second Brain user ids; X-ERI-* on the VTODO, so
    # other CalDAV clients ignore them and keep them
    created_by: Optional[str] = None
    completed_by: Optional[str] = None
    assigned_to: Optional[str] = None
    # the shared project this task belongs to (`brain_projects.id`), `X-ERI-PROJECT`
    # on the VTODO. Only an attribute: the task stays in its owner's store and
    # personal, whoever else is a member of that project.
    project_id: Optional[str] = None
    # changes made OUTSIDE ERI on a shared list (§36.9.1: Nextcloud web,
    # Tasks.org, Apple Reminders), from the watcher's sidecar store, never
    # written back to the VTODO. `*_ext` = by another app, person unknown.
    created_ext: bool = False
    completed_ext: bool = False
    changed_by: Optional[str] = None
    changed_ext: bool = False

    @property
    def ref(self) -> str:
        """Short stable handle for the assistant («[a1b2c3]»): the same on the
        app (it computes it the same way) and in every tool answer."""
        return task_ref(self.list_id, self.id)

    def to_json(self) -> Dict[str, Any]:
        d = asdict(self)
        d["reminders"] = [r.to_json() for r in self.reminders]
        d["ref"] = self.ref
        return d


def task_ref(list_id: str, task_id: str) -> str:
    return hashlib.sha1(f"{list_id}/{task_id}".encode()).hexdigest()[:6]


# ── dates ───────────────────────────────────────────────────────────────────

def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_when(value: Optional[str], tz: ZoneInfo):
    """`date` for a day, aware `datetime` for a time, None for empty. 422 otherwise."""
    if value is None or value == "":
        return None
    v = str(value).strip()
    if _DATE_RE.match(v):
        try:
            return date.fromisoformat(v)
        except ValueError:
            raise ApiError(422, "tasks.invalid", f"invalid date: {v}")
    try:
        dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError(422, "tasks.invalid", f"invalid date/time: {v}")
    # in the home ZONE (not the fixed offset that was written): «18:00 every
    # month» must stay 18:00 after a daylight-saving change
    return dt.astimezone(tz) if dt.tzinfo else dt.replace(tzinfo=tz)


def format_when(value, tz: ZoneInfo) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(tz).isoformat(timespec="seconds")
    return value.isoformat()


# ── validation of what clients send ─────────────────────────────────────────

EDITABLE = ("title", "notes", "done", "due", "start", "priority", "labels", "parent_uid",
            "rrule", "reminders", "position", "assigned_to", "project_id")
_PROJECT_RE = re.compile(r"^[A-Za-z0-9_:.-]{1,64}$")
_USER_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


def clean_changes(raw: Dict[str, Any], tz: ZoneInfo, *, create: bool) -> Dict[str, Any]:
    """Validated subset of `raw` (only the keys present; `create` requires a title)."""
    if not isinstance(raw, dict):
        raise ApiError(422, "tasks.invalid", "body must be a JSON object")
    out: Dict[str, Any] = {}
    if create or "title" in raw:
        t = raw.get("title")
        if not isinstance(t, str) or not " ".join(t.split()):
            raise ApiError(422, "tasks.invalid", "title is required")
        out["title"] = " ".join(t.split())[:TITLE_MAX]
    if "notes" in raw:
        n = raw.get("notes") or ""
        if not isinstance(n, str) or len(n) > NOTES_MAX:
            raise ApiError(422, "tasks.invalid", "notes must be a string up to 20,000 characters")
        out["notes"] = n
    if "done" in raw:
        if not isinstance(raw["done"], bool):
            raise ApiError(422, "tasks.invalid", "done must be a boolean")
        out["done"] = raw["done"]
    for k in ("due", "start"):
        if k in raw:
            v = raw.get(k)
            out[k] = format_when(parse_when(v, tz), tz) if v else None
    if "priority" in raw:
        p = raw.get("priority")
        if p is None:
            p = 0
        if not isinstance(p, int) or isinstance(p, bool) or p not in PRIORITIES:
            raise ApiError(422, "tasks.invalid", "priority must be 0 (none) to 3 (high)")
        out["priority"] = p
    if "labels" in raw:
        ls = raw.get("labels") or []
        if not isinstance(ls, list) or len(ls) > LABELS_MAX or not all(isinstance(x, str) for x in ls):
            raise ApiError(422, "tasks.invalid", "labels must be a list of up to 20 strings")
        seen: List[str] = []
        for x in ls:
            x = " ".join(x.replace(",", " ").split()).lstrip("#@")[:LABEL_MAX]
            if x and x.casefold() not in {s.casefold() for s in seen}:
                seen.append(x)
        out["labels"] = seen
    if "parent_uid" in raw:
        pu = raw.get("parent_uid")
        if pu is not None and (not isinstance(pu, str) or len(pu) > 255):
            raise ApiError(422, "tasks.invalid", "parent_uid must be a string")
        out["parent_uid"] = pu or None
    if "rrule" in raw:
        r = raw.get("rrule")
        if r:
            r = str(r).strip().upper()
            if r.startswith("RRULE:"):
                r = r[6:]
            if len(r) > RRULE_MAX or not _RRULE_RE.match(r):
                raise ApiError(422, "tasks.invalid", "rrule must be an RFC 5545 RRULE (FREQ=…)")
        out["rrule"] = r or None
    if "reminders" in raw:
        rs = raw.get("reminders") or []
        if not isinstance(rs, list) or len(rs) > REMINDERS_MAX:
            raise ApiError(422, "tasks.invalid", "reminders must be a list of up to 10 items")
        items: List[Reminder] = []
        for r in rs:
            if not isinstance(r, dict):
                raise ApiError(422, "tasks.invalid", "a reminder is {at} or {before_min}")
            if r.get("at"):
                at = parse_when(r["at"], tz)
                if not isinstance(at, datetime):
                    raise ApiError(422, "tasks.invalid", "reminder.at needs a time")
                items.append(Reminder(at=format_when(at, tz)))
            elif isinstance(r.get("before_min"), int) and not isinstance(r.get("before_min"), bool) \
                    and abs(r["before_min"]) <= 60 * 24 * 365:
                items.append(Reminder(before_min=r["before_min"]))
            else:
                raise ApiError(422, "tasks.invalid", "a reminder is {at} or {before_min}")
        out["reminders"] = items
    if "position" in raw:
        pos = raw.get("position")
        if pos is not None and (not isinstance(pos, int) or isinstance(pos, bool)):
            raise ApiError(422, "tasks.invalid", "position must be an integer")
        out["position"] = pos
    if "assigned_to" in raw:
        a = raw.get("assigned_to")
        if a is not None and a != "":
            if not isinstance(a, str) or not _USER_RE.match(a.strip().lower()):
                raise ApiError(422, "tasks.invalid", "assigned_to must be a user id")
            a = a.strip().lower()
        out["assigned_to"] = a or None
    if "project_id" in raw:
        pj = raw.get("project_id")
        if pj is not None and pj != "":
            if not isinstance(pj, str) or not _PROJECT_RE.match(pj.strip()):
                raise ApiError(422, "tasks.invalid", "project_id must be a project id")
            pj = pj.strip()
        out["project_id"] = pj or None
    return out


def apply_changes(task: Task, changes: Dict[str, Any]) -> Task:
    """A copy of `task` with the validated `changes` applied (completion time
    stamped/cleared here, so every adapter agrees)."""
    t = Task(**{**asdict(task), "reminders": list(task.reminders), "labels": list(task.labels)})
    for k, v in changes.items():
        setattr(t, k, v)
    if "done" in changes:
        if changes["done"] and not task.done:
            t.completed_at = iso_utc(utc_now())
        elif not changes["done"]:
            t.completed_at = None
    return t
