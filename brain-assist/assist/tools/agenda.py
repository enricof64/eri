# SPDX-License-Identifier: MPL-2.0
"""ERI Agenda tools (SPEC §35): free slots, calendar writes with confirmation,
task updates, the day's brief on demand.

Always the caller's own calendar and tasks (`ctx.principal.user_id`, the
writable scope). The calendar writes are two-step, like `mail_send`: the
first call returns a DRAFT (and a Yes/No card in the app), the event is
written only by a second call carrying `confirm_id`, in a LATER turn whose
user message is an explicit «sì». The phone's work calendar is not here: the
model reads it with the phone tool `calendar_events` and passes its events
to `calendar_free` as `busy`.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from datetime import time as clock
from typing import Any, Dict
from zoneinfo import ZoneInfo

from .. import brain, dates, idempotency, mail_rules
from ..agenda import slots
from ..config import settings
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report
from ..tasks import tools as task_tools
from .brain_tools import _tasks_ctx, not_linked

DRAFT_TTL_S = 600
MAX_DAYS = 14
CAL_NOT_LINKED = ("No calendar is linked for this user: event NOT created and no draft prepared. "
                  "Tell the user so, without asking for confirmation: they can link Nextcloud/CalDAV "
                  "in «Impostazioni → Moduli collegati».")


def _tz() -> ZoneInfo:
    return ZoneInfo(settings().timezone)


def _day(s: Any, default: date) -> date:
    try:
        return date.fromisoformat(str(s or "")[:10])
    except ValueError:
        return default


# ── calendar_free ───────────────────────────────────────────────────────────

async def _free(ctx: ToolContext, args: Dict[str, Any]) -> str:
    tz = _tz()
    now = datetime.now(tz)
    a = _day(args.get("start"), now.date())
    b = _day(args.get("end"), a + timedelta(days=1))
    if b <= a:
        b = a + timedelta(days=1)
    b = min(b, a + timedelta(days=MAX_DAYS))
    try:
        mins = max(5, min(int(args.get("min_minutes") or 30), 600))
    except (TypeError, ValueError):
        mins = 30
    t0 = slots.parse_hhmm(args.get("day_start"), clock(8, 0))
    t1 = slots.parse_hhmm(args.get("day_end"), clock(19, 0))
    d = await brain.calendar_events(ctx.principal.user_id, a.isoformat(), b.isoformat())
    evs = d.get("events") or []
    extra = [x for x in (args.get("busy") or []) if isinstance(x, dict)][:60]
    busy = slots.busy_of(evs, tz) + slots.busy_of(extra, tz)
    report(results=len(evs) + len(extra))
    lines = []
    day = a
    while day < b:
        if not (args.get("skip_weekend") and day.weekday() >= 5):
            free = slots.free_slots(day, busy, tz, t0, t1, mins, not_before=now if day == now.date() else None)
            got = ", ".join(slots.fmt_slot(x, y) for x, y in free) or "no free slot"
            lines.append(f"- {dates.giorno(day)} ({day.isoformat()}): {got}")
        day += timedelta(days=1)
    note = ("" if extra else "\nNote: the phone's work calendar is NOT included; if needed, "
            "read it with calendar_events and pass its events in busy.")
    return (f"Free slots of at least {mins} min between {t0:%H:%M} and {t1:%H:%M} "
            f"(all-day events do not block):\n" + "\n".join(lines) + note)


register(ServerTool(
    "calendar_free",
    "Find free slots in user's calendar. start/end YYYY-MM-DD (end excluded, default: start only, max 14 days); "
    "min_minutes (30); day_start/day_end HH:MM (08:00-19:00); busy: additional events to consider, e.g. "
    "phone's work calendar [{start, end}] ISO; skip_weekend.",
    {"type": "object", "properties": {
        "start": {"type": "string"}, "end": {"type": "string"},
        "min_minutes": {"type": "integer"}, "day_start": {"type": "string"},
        "day_end": {"type": "string"}, "skip_weekend": {"type": "boolean"},
        "busy": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "string"}, "end": {"type": "string"}}}}}},
    _free, source="caldav", ability="free slots", idempotency="natural"))


# ── drafts (calendar writes) ────────────────────────────────────────────────

@dataclass
class Draft:
    id: str
    user_id: str
    turn_id: str
    tool: str
    fields: Dict[str, Any]
    uid: str = ""
    text: str = ""
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def _draft(ctx: ToolContext, tool: str, fields: Dict[str, Any], text: str, uid: str = "") -> str:
    _purge()
    d = Draft(uuid.uuid4().hex[:8], ctx.principal.user_id, ctx.turn_id, tool, fields, uid, text)
    DRAFTS[d.id] = d
    ctx.confirm = {"id": d.id, "tool": tool, "text": text}
    report(source="caldav:draft", results=0)
    return (f"DRAFT, NOT WRITTEN YET: {text}\nAsk the user to confirm. Only if their "
            f"NEXT message is a yes, call {tool} again with confirm_id=\"{d.id}\" "
            "(valid 10 minutes). If they ask for changes, prepare a new draft.")


def _take(ctx: ToolContext, tool: str, cid: str) -> Any:
    """The draft to execute, or the text explaining why not."""
    _purge()
    d = DRAFTS.get(cid.strip())
    if d is None or d.tool != tool or d.user_id != ctx.principal.user_id:
        return "Draft expired or unknown: prepare a new one."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Do not confirm on your own: ask the user and wait for their answer."
    if not mail_rules.is_confirmation(ctx.user_text):
        return ("Not written: the user's message is not an explicit confirmation (yes). "
                "Ask again or prepare a new draft.")
    DRAFTS.pop(d.id, None)            # one draft, one write: even if it fails
    return d


def _when_text(start: str, end: str, all_day: bool) -> str:
    tz = _tz()
    if all_day:
        return f"{dates.giorno(date.fromisoformat(start[:10]))}, tutto il giorno"
    a = slots.to_local(start, tz)
    b = slots.to_local(end, tz) if end else None
    if a is None:
        return start
    return f"{dates.giorno(a)} {a:%H:%M}" + (f"–{b:%H:%M}" if b else "")


def _iso_ok(s: str, all_day: bool) -> bool:
    try:
        if all_day:
            date.fromisoformat(s[:10])
        else:
            datetime.fromisoformat(s.replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


# ── calendar_add ────────────────────────────────────────────────────────────

async def _add(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if args.get("confirm_id"):
        d = _take(ctx, "calendar_add", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        try:
            ev = await brain.calendar_create(ctx.principal.user_id, d.fields)
        except ApiError as e:
            return f"Event not created ({e.code}): {e.message}"
        return f"Created in «{ev.get('calendar') or 'calendar'}»: {d.text}."
    summary = str(args.get("summary") or "").strip()[:200]
    start = str(args.get("start") or "").strip()
    end = str(args.get("end") or "").strip()
    all_day = bool(args.get("all_day")) or len(start) == 10
    if not summary or not start:
        return "summary and start are required."
    if not _iso_ok(start, all_day) or (end and not _iso_ok(end, all_day)):
        return "start/end: YYYY-MM-DD for all day, YYYY-MM-DDTHH:MM otherwise."
    fields = {"summary": summary, "start": start, "all_day": all_day}
    for k in ("end", "location", "description", "calendar"):
        v = str(args.get(k) or "").strip()
        if v:
            fields[k] = v[:1000]
    # no calendar at all: no draft, no «lo confermi?» for an event that cannot be written
    if await brain.calendar_linked(ctx.principal.user_id) is False:
        report(err="calendar.not_linked")
        return CAL_NOT_LINKED
    loc = f" @ {fields['location']}" if fields.get("location") else ""
    return _draft(ctx, "calendar_add", fields, f"«{summary}» {_when_text(start, end, all_day)}{loc}")


register(ServerTool(
    "calendar_add",
    "Create an event in user's calendar (ERI Brain), two steps: first call prepares a draft for confirmation; "
    "after user's yes call with confirm_id. start/end ISO (YYYY-MM-DD = all day; end default +1h); calendar: name, optional.",
    {"type": "object", "properties": {
        "summary": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
        "all_day": {"type": "boolean"}, "location": {"type": "string"},
        "description": {"type": "string"}, "calendar": {"type": "string"},
        "confirm_id": {"type": "string"}}},
    _add, source="caldav", ability="adding or moving events (with confirmation)", idempotency="key", idem_fields=("summary", "start", "calendar"), idem_when=idempotency.unconfirmed))


# ── calendar_move ───────────────────────────────────────────────────────────

def _matches(ev: dict, q: str) -> bool:
    return q.lower() in (ev.get("summary") or "").lower()


async def _move(ctx: ToolContext, args: Dict[str, Any]) -> str:
    uid_user = ctx.principal.user_id
    if args.get("confirm_id"):
        d = _take(ctx, "calendar_move", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        try:
            await brain.calendar_update(uid_user, d.uid, d.fields)
        except ApiError as e:
            return f"Event not changed ({e.code}): {e.message}"
        return f"Done: {d.text}."
    title = str(args.get("title") or "").strip()
    on = _day(args.get("date"), datetime.now(_tz()).date())
    if not title:
        return "Give the (even partial) title of the event to move and its current date (date)."
    evs = (await brain.calendar_events(uid_user, on.isoformat(),
                                       (on + timedelta(days=1)).isoformat())).get("events") or []
    hits = [e for e in evs if _matches(e, title) and e.get("uid")]
    report(results=len(hits))
    if not hits:
        names = "; ".join(f"{e.get('summary')}" for e in evs[:10]) or "none"
        return f"No event «{title}» on {on.isoformat()}. Events of that day: {names}."
    if len(hits) > 1:
        return "Several events match: " + "; ".join(
            f"«{e.get('summary')}» {_when_text(e.get('start') or '', e.get('end') or '', bool(e.get('all_day')))}"
            for e in hits[:5]) + ". Narrow down the title."
    ev = hits[0]
    fields: Dict[str, Any] = {}
    start, end = str(args.get("start") or "").strip(), str(args.get("end") or "").strip()
    all_day = bool(ev.get("all_day")) if args.get("all_day") is None else bool(args.get("all_day"))
    if start:
        if not _iso_ok(start, all_day) or (end and not _iso_ok(end, all_day)):
            return "start/end: YYYY-MM-DD for all day, YYYY-MM-DDTHH:MM otherwise."
        fields["start"] = start
        if not end and not all_day:      # keep the duration
            a0, b0 = slots.to_local(ev.get("start") or "", _tz()), slots.to_local(ev.get("end") or "", _tz())
            a1 = slots.to_local(start, _tz())
            if a0 and b0 and a1:
                end = (a1 + (b0 - a0)).replace(tzinfo=None).isoformat(timespec="minutes")
        if end:
            fields["end"] = end
        if args.get("all_day") is not None:
            fields["all_day"] = all_day
    for k in ("summary", "location"):
        if args.get(k) is not None:
            fields[k] = str(args[k]).strip()[:200]
    if not fields:
        return "What should change? Give start (and end if needed), summary or location."
    old = _when_text(ev.get("start") or "", ev.get("end") or "", bool(ev.get("all_day")))
    new = _when_text(fields.get("start") or ev.get("start") or "", fields.get("end") or "",
                     all_day) if start else old
    what = fields.get("summary") or ev.get("summary")
    text = f"«{ev.get('summary')}» da {old} a {new}" if start else f"«{ev.get('summary')}» → «{what}»"
    if fields.get("location"):
        text += f" @ {fields['location']}"
    return _draft(ctx, "calendar_move", fields, text, uid=ev["uid"])


register(ServerTool(
    "calendar_move",
    "Move or edit user's calendar event, two steps like calendar_add (draft, then confirm_id after yes). "
    "title: part of title; date: its CURRENT date YYYY-MM-DD; start/end: new times ISO (no end keeps duration); "
    "summary/location: new values. Recurring event changes across entire series.",
    {"type": "object", "properties": {
        "title": {"type": "string"}, "date": {"type": "string"}, "start": {"type": "string"},
        "end": {"type": "string"}, "all_day": {"type": "boolean"}, "summary": {"type": "string"},
        "location": {"type": "string"}, "confirm_id": {"type": "string"}}},
    _move, source="caldav", ability="adding or moving events (with confirmation)", idempotency="natural"))


# ── task_update ─────────────────────────────────────────────────────────────

async def _task_update(ctx: ToolContext, args: Dict[str, Any]) -> str:
    tctx = await _tasks_ctx(ctx)
    if tctx is None:
        return not_linked()
    report(source=tctx.kind)
    return await task_tools.update_text(tctx, args)


register(ServerTool(
    "task_update",
    "Update an open task: done=true to mark complete (if recurring moves to next due date), "
    "due_date YYYY-MM-DD (+ time HH:MM) to reschedule, title, priority, notes, assign_to (person from shared list: "
    "«assegna ad Anna»; «nessuno» unassigns). id: the reference in [] from task_list.",
    task_tools.TASK_UPDATE_PARAMS, _task_update, source="tasks", idempotency="natural"))


# ── agenda_brief ────────────────────────────────────────────────────────────

async def _brief(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """The brief of today (or of another day) as text: same sources and
    sections as the morning brief, nothing sent, the phone's cached events
    left alone. Weather and mail only for today."""
    from .. import jobs
    from ..agenda import brief as agenda_brief
    from ..agenda import prefs as agenda_prefs
    uid = ctx.principal.user_id
    tz = _tz()
    now = datetime.now(tz)
    day = _day(args.get("date"), now.date())
    if day == now.date():
        today, ref = await brain.today(uid), now
        secs = [s for s in agenda_prefs.SECTIONS if s not in ("work", "sleep")]
    else:
        evs = await brain.calendar_events(uid, day.isoformat(), (day + timedelta(days=1)).isoformat())
        today, ref = {"events": evs.get("events") or []}, datetime.combine(day, clock(12, 0), tzinfo=tz)
        secs = ["events", "dinner"]
    weather = await jobs._weather_line() if "weather" in secs else ""
    facts = jobs._briefing_facts(today, weather, "", ref, secs)
    facts.update(await agenda_brief.extras(uid, ref, secs, False, consume=False))
    report(results=len(facts.get("agenda") or []))
    return agenda_brief.render_full(facts, f"{dates.giorno(day)} ({day.isoformat()})")


register(ServerTool(
    "agenda_brief",
    "User's day overview: ERI Brain calendar events, overdue and due tasks, reminders, weather, dinner menu "
    "and shopping list (ERI Chef), important mail. date YYYY-MM-DD (default today; other days events and dinner only). "
    "Phone's work calendar not included: read with calendar_events.",
    {"type": "object", "properties": {"date": {"type": "string"}}},
    # invites, mail subjects, recipes: data (SPEC §39)
    _brief, timeout_s=60, source="agenda", untrusted="day overview (calendar, mail, tasks)",
    max_chars=8000, ability="day overview", idempotency="natural"))

AGENDA_TOOL_NAMES = ["calendar_free", "calendar_add", "calendar_move", "task_update", "agenda_brief"]
