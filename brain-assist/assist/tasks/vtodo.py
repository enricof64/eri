# SPDX-License-Identifier: AGPL-3.0-only
"""Task <-> VTODO (RFC 5545 §3.6.2), as Tasks.org, Nextcloud Tasks, DAVx5/jtx
and Apple Reminders write it.

| Task           | VTODO                                                         |
|----------------|---------------------------------------------------------------|
| title / notes  | SUMMARY / DESCRIPTION                                         |
| done           | STATUS:COMPLETED + COMPLETED + PERCENT-COMPLETE:100 (CANCELLED reads as done) |
| due / start    | DUE / DTSTART (VALUE=DATE for a day; UTC for a time, TZID+VTIMEZONE when recurring) |
| priority 3/2/1 | PRIORITY 1 / 5 / 9 (1–4 high, 5 medium, 6–9 low, 0 none)      |
| labels         | CATEGORIES                                                    |
| parent_uid     | RELATED-TO;RELTYPE=PARENT                                     |
| rrule          | RRULE (DTSTART set to DUE when missing: the series needs one) |
| reminders      | VALARM ACTION:DISPLAY, TRIGGER;RELATED=END:-PT15M or TRIGGER;VALUE=DATE-TIME |
| position       | X-APPLE-SORT-ORDER (what Apple, Nextcloud Tasks and Tasks.org sort by) |
| created_by     | X-ERI-CREATED-BY (Second Brain user id; §36.9 shared lists)    |
| completed_by   | X-ERI-COMPLETED-BY (read only while the task is done)          |
| assigned_to    | X-ERI-ASSIGNEE (not ATTENDEE: that would make Nextcloud send iMIP invitations) |
| project_id     | X-ERI-PROJECT (a `brain_projects.id`; an attribute, the task stays in its list) |

Updating starts from the stored VTODO and touches only these properties:
everything else (X-* of other clients, attachments, geo…) survives.
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import List, Optional, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import ical
from .ical import Component, Prop
from .model import Reminder, Task, format_when, iso_utc, parse_when, utc_now

PRODID = "-//ERI//ERI Task//IT"
X_CREATED_BY = "X-ERI-CREATED-BY"
X_COMPLETED_BY = "X-ERI-COMPLETED-BY"
X_ASSIGNEE = "X-ERI-ASSIGNEE"
X_PROJECT = "X-ERI-PROJECT"
_PEOPLE = (("created_by", X_CREATED_BY), ("completed_by", X_COMPLETED_BY), ("assigned_to", X_ASSIGNEE))


def _who(todo: Component, name: str) -> Optional[str]:
    v = todo.text(name).strip().lower()
    return v[:64] or None
_DUR_RE = re.compile(r"^([+-])?P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


# ── date values ─────────────────────────────────────────────────────────────

def _zone(name: Optional[str], fallback: ZoneInfo) -> ZoneInfo:
    if not name:
        return fallback
    n = name.strip('"')
    for cand in (n, n.split("/", 3)[-1] if n.startswith("/") else n):
        try:
            return ZoneInfo(cand)
        except (ZoneInfoNotFoundError, ValueError):
            continue
    return fallback


def read_when(p: Optional[Prop], tz: ZoneInfo):
    """date | aware datetime | None from a DUE/DTSTART/COMPLETED property."""
    if p is None or not p.value.strip():
        return None
    v = p.value.strip()
    try:
        if (p.param("VALUE") or "").upper() == "DATE" or len(v) == 8:
            return date(int(v[0:4]), int(v[4:6]), int(v[6:8]))
        dt = datetime(int(v[0:4]), int(v[4:6]), int(v[6:8]),
                      int(v[9:11]), int(v[11:13]), int(v[13:15] or 0))
    except (ValueError, IndexError):
        return None
    if v.endswith("Z"):
        return dt.replace(tzinfo=timezone.utc)
    return dt.replace(tzinfo=_zone(p.param("TZID"), tz))


def _utc_stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def write_when(c: Component, name: str, value, tz: ZoneInfo, *, local: bool) -> None:
    """`local` = keep the wall-clock time in `tz` (recurring tasks: 18:00 stays
    18:00 across daylight saving), otherwise UTC."""
    if value is None:
        c.remove(name)
    elif isinstance(value, datetime):
        if local:
            c.set(name, value.astimezone(tz).strftime("%Y%m%dT%H%M%S"), [("TZID", tz.key)])
        else:
            c.set(name, _utc_stamp(value))
    else:
        c.set(name, value.strftime("%Y%m%d"), [("VALUE", "DATE")])


def _dur_minutes(raw: str) -> Optional[int]:
    m = _DUR_RE.match(raw.strip().upper())
    if not m:
        return None
    sign = -1 if m.group(1) == "-" else 1
    w, d, h, mi, s = (int(x or 0) for x in m.groups()[1:])
    return sign * (((w * 7 + d) * 24 + h) * 60 + mi + (1 if s >= 30 else 0))


def _dur(minutes_before: int) -> str:
    m = abs(minutes_before)
    sign = "-" if minutes_before > 0 else ""
    if m and m % 1440 == 0:
        return f"{sign}P{m // 1440}D"
    h, mm = divmod(m, 60)
    body = (f"{h}H" if h else "") + (f"{mm}M" if mm or not h else "")
    return f"{sign}PT{body}"


# ── VTIMEZONE for a recurring task with a time ──────────────────────────────

def _transitions(tz: ZoneInfo, year: int) -> List[datetime]:
    """UTC instants in `year` where the offset of `tz` changes (hour precision)."""
    out = []
    t = datetime(year, 1, 1, tzinfo=timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    prev = t.astimezone(tz).utcoffset()
    step = timedelta(days=1)
    while t < end:
        n = t + step
        off = n.astimezone(tz).utcoffset()
        if off != prev:
            lo, hi = t, n                                # binary search to the minute
            while hi - lo > timedelta(minutes=1):
                mid = lo + (hi - lo) / 2
                if mid.astimezone(tz).utcoffset() == prev:
                    lo = mid
                else:
                    hi = mid
            out.append(hi.replace(second=0, microsecond=0))
            prev = off
        t = n
    return out


def _offset(td: timedelta) -> str:
    s = int(td.total_seconds())
    sign = "-" if s < 0 else "+"
    h, m = divmod(abs(s) // 60, 60)
    return f"{sign}{h:02d}{m:02d}"


def vtimezone(tz: ZoneInfo, year: int) -> Component:
    """A VTIMEZONE for `tz` with yearly rules deduced from `year`'s transitions
    (nth or last weekday of the month, as the EU/US rules are)."""
    vt = Component("VTIMEZONE", [Prop("TZID", [], tz.key)])
    trans = _transitions(tz, year)
    if not trans:
        off = datetime(year, 1, 1, tzinfo=timezone.utc).astimezone(tz)
        std = Component("STANDARD", [Prop("DTSTART", [], "19700101T000000"),
                                     Prop("TZOFFSETFROM", [], _offset(off.utcoffset())),
                                     Prop("TZOFFSETTO", [], _offset(off.utcoffset())),
                                     Prop("TZNAME", [], off.tzname() or tz.key)])
        vt.subs.append(std)
        return vt
    days = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
    for t in trans:
        before = (t - timedelta(minutes=1)).astimezone(tz)
        after = t.astimezone(tz)
        local = (t.replace(tzinfo=None) + before.utcoffset())     # wall time before the change
        last = (local.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        nth = "-1" if local.day + 7 > last.day else str((local.day - 1) // 7 + 1)
        kind = "DAYLIGHT" if (after.dst() or timedelta(0)) > timedelta(0) else "STANDARD"
        vt.subs.append(Component(kind, [
            Prop("DTSTART", [], f"1970{local.strftime('%m%d')}T{local.strftime('%H%M%S')}"),
            Prop("TZOFFSETFROM", [], _offset(before.utcoffset())),
            Prop("TZOFFSETTO", [], _offset(after.utcoffset())),
            Prop("TZNAME", [], after.tzname() or kind),
            Prop("RRULE", [], f"FREQ=YEARLY;BYMONTH={local.month};BYDAY={nth}{days[local.weekday()]}"),
        ]))
    return vt


# ── read ────────────────────────────────────────────────────────────────────

def vtodo_of(cal: Component) -> Optional[Component]:
    return cal.sub("VTODO")


def priority_from_ical(raw: str) -> int:
    try:
        p = int(raw)
    except (TypeError, ValueError):
        return 0
    if 1 <= p <= 4:
        return 3
    if p == 5:
        return 2
    if 6 <= p <= 9:
        return 1
    return 0


def priority_to_ical(p: int) -> Optional[str]:
    return {3: "1", 2: "5", 1: "9"}.get(p)


def _reminders(todo: Component, tz: ZoneInfo) -> List[Reminder]:
    out: List[Reminder] = []
    for a in todo.subs_named("VALARM"):
        r = _alarm_reminder(a, tz)
        if r is not None:
            out.append(r)
    return out


def _alarm_reminder(a: Component, tz: ZoneInfo) -> Optional[Reminder]:
    trig = a.get("TRIGGER")
    if trig is None:
        return None
    if (trig.param("VALUE") or "").upper() == "DATE-TIME":
        when = read_when(trig, tz)
        return Reminder(at=format_when(when, tz)) if isinstance(when, datetime) else None
    mins = _dur_minutes(trig.value)
    return None if mins is None else Reminder(before_min=-mins)


def to_task(cal: Component, *, list_id: str, task_id: str, etag: Optional[str],
            tz: ZoneInfo) -> Optional[Task]:
    todo = vtodo_of(cal)
    if todo is None:
        return None
    status = (todo.text("STATUS") or "").upper()
    labels: List[str] = []
    for p in todo.get_all("CATEGORIES"):
        for x in ical.split_list(p.value):
            if x.casefold() not in {s.casefold() for s in labels}:
                labels.append(x)
    parent = None
    for p in todo.get_all("RELATED-TO"):
        if (p.param("RELTYPE") or "PARENT").upper() == "PARENT" and p.value.strip():
            parent = ical.unescape(p.value.strip())
            break
    pos = todo.text("X-APPLE-SORT-ORDER").strip()
    completed = read_when(todo.get("COMPLETED"), tz)
    created = read_when(todo.get("CREATED"), tz)
    modified = read_when(todo.get("LAST-MODIFIED"), tz) or read_when(todo.get("DTSTAMP"), tz)
    rr = todo.get("RRULE")
    done = status in ("COMPLETED", "CANCELLED")
    return Task(
        id=task_id, list_id=list_id, uid=todo.text("UID"),
        title=todo.text("SUMMARY").strip(), notes=todo.text("DESCRIPTION"),
        done=done,
        completed_at=iso_utc(completed) if isinstance(completed, datetime) else None,
        due=format_when(read_when(todo.get("DUE"), tz), tz),
        start=format_when(read_when(todo.get("DTSTART"), tz), tz),
        priority=priority_from_ical(todo.text("PRIORITY")),
        labels=labels, parent_uid=parent,
        rrule=rr.value.strip() if rr is not None and rr.value.strip() else None,
        reminders=_reminders(todo, tz),
        position=int(pos) if pos.lstrip("-").isdigit() else None,
        etag=etag,
        created=iso_utc(created) if isinstance(created, datetime) else None,
        modified=iso_utc(modified) if isinstance(modified, datetime) else None,
        created_by=_who(todo, X_CREATED_BY),
        # another client may have reopened it without knowing our property
        completed_by=_who(todo, X_COMPLETED_BY) if done else None,
        assigned_to=_who(todo, X_ASSIGNEE),
        project_id=todo.text(X_PROJECT).strip()[:64] or None,
    )


# ── write ───────────────────────────────────────────────────────────────────

def new_calendar(uid: Optional[str] = None) -> Tuple[Component, str]:
    uid = uid or str(uuid.uuid4())
    now = _utc_stamp(utc_now())
    todo = Component("VTODO", [Prop("UID", [], ical.escape(uid)), Prop("DTSTAMP", [], now),
                               Prop("CREATED", [], now)])
    cal = Component("VCALENDAR", [Prop("VERSION", [], "2.0"), Prop("PRODID", [], PRODID)], [todo])
    return cal, uid


def apply(cal: Component, task: Task, tz: ZoneInfo, *, fields: Optional[set] = None) -> Component:
    """Writes `task` into `cal`'s VTODO, only the `fields` given (None = all)."""
    todo = vtodo_of(cal)
    if todo is None:
        todo = Component("VTODO", [Prop("UID", [], ical.escape(task.uid or str(uuid.uuid4())))])
        cal.subs.append(todo)

    def want(f: str) -> bool:
        return fields is None or f in fields

    if want("title"):
        todo.set_text("SUMMARY", task.title)
    if want("notes"):
        if task.notes:
            todo.set_text("DESCRIPTION", task.notes)
        else:
            todo.remove("DESCRIPTION")
    if want("done"):
        if task.done:
            todo.set("STATUS", "COMPLETED")
            todo.set("PERCENT-COMPLETE", "100")
            done_at = parse_when(task.completed_at, tz) if task.completed_at else utc_now()
            todo.set("COMPLETED", _utc_stamp(done_at if isinstance(done_at, datetime) else utc_now()))
        else:
            todo.set("STATUS", "NEEDS-ACTION")
            todo.remove("COMPLETED")
            todo.remove("PERCENT-COMPLETE")
    recurring = bool(task.rrule)
    if want("due") or want("rrule") or want("start"):
        due = parse_when(task.due, tz)
        start = parse_when(task.start, tz)
        if recurring and start is None:
            start = due                      # a series needs DTSTART (RFC 5545 §3.8.5.3)
        local = recurring and (isinstance(due, datetime) or isinstance(start, datetime))
        write_when(todo, "DUE", due, tz, local=local)
        if want("start") or recurring:
            write_when(todo, "DTSTART", start, tz, local=local)
        if local and not any(v.text("TZID") == tz.key for v in cal.subs_named("VTIMEZONE")):
            cal.subs.insert(0, vtimezone(tz, utc_now().year))
    if want("rrule"):
        if task.rrule:
            todo.set("RRULE", task.rrule)
        else:
            todo.remove("RRULE")
    if want("priority"):
        p = priority_to_ical(task.priority)
        if p:
            todo.set("PRIORITY", p)
        else:
            todo.remove("PRIORITY")
    if want("labels"):
        if task.labels:
            todo.set("CATEGORIES", ",".join(ical.escape(x) for x in task.labels))
        else:
            todo.remove("CATEGORIES")
    if want("parent_uid"):
        others = [p for p in todo.get_all("RELATED-TO")
                  if (p.param("RELTYPE") or "PARENT").upper() != "PARENT"]
        todo.remove("RELATED-TO")
        todo.props.extend(others)
        if task.parent_uid:
            todo.props.append(Prop("RELATED-TO", [("RELTYPE", "PARENT")], ical.escape(task.parent_uid)))
    if want("position"):
        if task.position is None:
            todo.remove("X-APPLE-SORT-ORDER")
        else:
            todo.set("X-APPLE-SORT-ORDER", str(task.position))
    if want("reminders"):
        keep = [a for a in todo.subs if a.name != "VALARM" or _alarm_reminder(a, tz) is None]
        todo.subs = keep
        for r in task.reminders:
            if r.at:
                at = parse_when(r.at, tz)
                trig = Prop("TRIGGER", [("VALUE", "DATE-TIME")], _utc_stamp(at))
            else:
                trig = Prop("TRIGGER", [("RELATED", "END")], _dur(int(r.before_min or 0)))
            todo.subs.append(Component("VALARM", [
                Prop("ACTION", [], "DISPLAY"), Prop("DESCRIPTION", [], ical.escape(task.title or "ERI Task")),
                trig]))
    for attr, prop in _PEOPLE:
        if want(attr):
            v = getattr(task, attr, None)
            if v:
                todo.set_text(prop, v)
            elif attr != "created_by":           # who created it is never erased
                todo.remove(prop)
    if want("project_id"):
        if task.project_id:
            todo.set_text(X_PROJECT, task.project_id)
        else:
            todo.remove(X_PROJECT)
    now = _utc_stamp(utc_now())
    todo.set("LAST-MODIFIED", now)
    todo.set("DTSTAMP", now)
    seq = todo.text("SEQUENCE").strip()
    todo.set("SEQUENCE", str(int(seq) + 1 if seq.isdigit() else 0))
    return cal
