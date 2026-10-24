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

from .. import brain, dates, mail_rules
from ..agenda import slots
from ..config import settings
from ..errors import ApiError
from . import ServerTool, ToolContext, register, report
from ..tasks import tools as task_tools
from .brain_tools import _tasks_ctx, not_linked

DRAFT_TTL_S = 600
MAX_DAYS = 14
CAL_NOT_LINKED = ("Nessun calendario collegato per te: evento NON creato e nessuna bozza preparata. "
                  "Dillo all'utente così, senza chiedere conferme: può collegare Nextcloud/CalDAV "
                  "in Impostazioni → Moduli collegati.")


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
            got = ", ".join(slots.fmt_slot(x, y) for x, y in free) or "nessuno spazio libero"
            lines.append(f"- {dates.giorno(day)} ({day.isoformat()}): {got}")
        day += timedelta(days=1)
    note = ("" if extra else "\nNota: il calendario di lavoro del telefono NON è incluso; se serve, "
            "leggilo con calendar_events e passa i suoi eventi in busy.")
    return (f"Spazi liberi di almeno {mins} min fra {t0:%H:%M} e {t1:%H:%M} "
            f"(eventi «tutto il giorno» non bloccano):\n" + "\n".join(lines) + note)


register(ServerTool(
    "calendar_free",
    "Trova gli spazi liberi nel calendario dell'utente. start/end YYYY-MM-DD (end escluso, "
    "default: solo start, al massimo 14 giorni); min_minutes (30); day_start/day_end HH:MM "
    "(08:00-19:00); busy: impegni in più da considerare, es. quelli del calendario di lavoro "
    "del telefono [{start, end}] ISO; skip_weekend.",
    {"type": "object", "properties": {
        "start": {"type": "string"}, "end": {"type": "string"},
        "min_minutes": {"type": "integer"}, "day_start": {"type": "string"},
        "day_end": {"type": "string"}, "skip_weekend": {"type": "boolean"},
        "busy": {"type": "array", "items": {"type": "object", "properties": {
            "start": {"type": "string"}, "end": {"type": "string"}}}}}},
    _free, source="caldav"))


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
    return (f"BOZZA, NON ANCORA SCRITTA: {text}\nChiedi conferma all'utente. Solo se nel suo "
            f"PROSSIMO messaggio risponde sì, richiama {tool} con confirm_id=\"{d.id}\" "
            "(vale 10 minuti). Se chiede modifiche, prepara una nuova bozza.")


def _take(ctx: ToolContext, tool: str, cid: str) -> Any:
    """The draft to execute, or the text explaining why not."""
    _purge()
    d = DRAFTS.get(cid.strip())
    if d is None or d.tool != tool or d.user_id != ctx.principal.user_id:
        return "Bozza scaduta o sconosciuta: preparane una nuova."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Non confermare da solo: chiedi all'utente e aspetta la sua risposta."
    if not mail_rules.is_confirmation(ctx.user_text):
        return ("Non scritto: il messaggio dell'utente non è una conferma esplicita (sì). "
                "Chiedi di nuovo o prepara una nuova bozza.")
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
            return f"Evento non creato ({e.code}): {e.message}"
        return f"Creato in «{ev.get('calendar') or 'calendario'}»: {d.text}."
    summary = str(args.get("summary") or "").strip()[:200]
    start = str(args.get("start") or "").strip()
    end = str(args.get("end") or "").strip()
    all_day = bool(args.get("all_day")) or len(start) == 10
    if not summary or not start:
        return "Servono summary e start."
    if not _iso_ok(start, all_day) or (end and not _iso_ok(end, all_day)):
        return "start/end: YYYY-MM-DD per tutto il giorno, YYYY-MM-DDTHH:MM altrimenti."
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
    "Crea un evento nel calendario dell'utente (ERI Brain), in due passi: la prima chiamata "
    "prepara una bozza da far confermare; dopo il «sì» dell'utente richiamalo con confirm_id. "
    "start/end ISO (YYYY-MM-DD = tutto il giorno; end default +1 h); calendar: nome, opzionale.",
    {"type": "object", "properties": {
        "summary": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
        "all_day": {"type": "boolean"}, "location": {"type": "string"},
        "description": {"type": "string"}, "calendar": {"type": "string"},
        "confirm_id": {"type": "string"}}},
    _add, source="caldav"))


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
            return f"Evento non modificato ({e.code}): {e.message}"
        return f"Fatto: {d.text}."
    title = str(args.get("title") or "").strip()
    on = _day(args.get("date"), datetime.now(_tz()).date())
    if not title:
        return "Indica il titolo (anche parziale) dell'evento da spostare e la sua data attuale (date)."
    evs = (await brain.calendar_events(uid_user, on.isoformat(),
                                       (on + timedelta(days=1)).isoformat())).get("events") or []
    hits = [e for e in evs if _matches(e, title) and e.get("uid")]
    report(results=len(hits))
    if not hits:
        names = "; ".join(f"{e.get('summary')}" for e in evs[:10]) or "nessuno"
        return f"Nessun evento «{title}» il {on.isoformat()}. Eventi di quel giorno: {names}."
    if len(hits) > 1:
        return "Più eventi corrispondono: " + "; ".join(
            f"«{e.get('summary')}» {_when_text(e.get('start') or '', e.get('end') or '', bool(e.get('all_day')))}"
            for e in hits[:5]) + ". Precisa il titolo."
    ev = hits[0]
    fields: Dict[str, Any] = {}
    start, end = str(args.get("start") or "").strip(), str(args.get("end") or "").strip()
    all_day = bool(ev.get("all_day")) if args.get("all_day") is None else bool(args.get("all_day"))
    if start:
        if not _iso_ok(start, all_day) or (end and not _iso_ok(end, all_day)):
            return "start/end: YYYY-MM-DD per tutto il giorno, YYYY-MM-DDTHH:MM altrimenti."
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
        return "Cosa cambio? Indica start (e se serve end), summary o location."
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
    "Sposta o modifica un evento del calendario dell'utente, in due passi come calendar_add "
    "(bozza, poi confirm_id dopo il «sì»). title: parte del titolo; date: la sua data ATTUALE "
    "YYYY-MM-DD; start/end: nuovi orari ISO (senza end la durata resta); summary/location: "
    "nuovi valori. Un evento ricorrente cambia in tutta la serie.",
    {"type": "object", "properties": {
        "title": {"type": "string"}, "date": {"type": "string"}, "start": {"type": "string"},
        "end": {"type": "string"}, "all_day": {"type": "boolean"}, "summary": {"type": "string"},
        "location": {"type": "string"}, "confirm_id": {"type": "string"}}},
    _move, source="caldav"))


# ── task_update ─────────────────────────────────────────────────────────────

async def _task_update(ctx: ToolContext, args: Dict[str, Any]) -> str:
    tctx = await _tasks_ctx(ctx)
    if tctx is None:
        return not_linked()
    report(source=tctx.kind)
    return await task_tools.update_text(tctx, args)


register(ServerTool(
    "task_update",
    "Aggiorna un task aperto: done=true per completarlo (se si ripete passa alla prossima "
    "scadenza), due_date YYYY-MM-DD (+ time HH:MM) per riprogrammarlo, title, priority, notes, "
    "assign_to (persona di una lista condivisa: «assegna ad Anna»; «nessuno» toglie). "
    "id: il riferimento fra [] di task_list.",
    task_tools.TASK_UPDATE_PARAMS, _task_update, source="tasks"))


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
    "Il quadro della giornata dell'utente: impegni del calendario di ERI Brain, task scaduti "
    "e in scadenza, promemoria, meteo, cena in menu e lista della spesa (ERI Chef), posta "
    "importante. date YYYY-MM-DD (default oggi; per altri giorni solo impegni e cena). Il "
    "calendario di lavoro del telefono non c'è: leggilo con calendar_events.",
    {"type": "object", "properties": {"date": {"type": "string"}}},
    # invites, mail subjects, recipes: data (SPEC §39)
    _brief, timeout_s=60, source="agenda", untrusted="quadro della giornata (calendario, posta, task)",
    max_chars=8000))

AGENDA_TOOL_NAMES = ["calendar_free", "calendar_add", "calendar_move", "task_update", "agenda_brief"]
