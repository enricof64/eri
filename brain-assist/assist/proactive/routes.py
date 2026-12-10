# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/proactive` (SPEC §164.5): the person's settings, the «Cosa ha fatto
ERI oggi» log, the noise counters, and the accept / dismiss of a proposal.
Always the CALLER's own data (no `user_id` parameter); a service token is
refused. The web Settings and the apps use the same routes."""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..errors import ApiError
from . import cards, context, engine, enrich, funnel, handoff, prefs, rules, schedule, store, suggest

router = APIRouter(prefix="/v1/proactive")
log = logging.getLogger(__name__)


def _person(p: Principal) -> str:
    if p.unrestricted:
        raise ApiError(403, "proactive.person_only", "proactive ERI works on a person's own token")
    from .. import spaces
    return spaces.person(p)


def _view(uid: str) -> Dict[str, Any]:
    return {**prefs.get(uid), "defaults": prefs.DEFAULTS, "default_sources": prefs.DEFAULT_SOURCES,
            "limits": {k: {"min": a, "max": b} for k, (a, b) in prefs.LIMITS.items()},
            "infra_owner": uid == engine.infra_user(), "infra_active": engine.infra_active()
            if uid == engine.infra_user() else False, "server_enabled": engine.enabled()}


class PrefsIn(BaseModel):
    enabled: Optional[bool] = None
    sources: Optional[Dict[str, bool]] = None
    budget_hour: Optional[int] = None
    budget_day: Optional[int] = None
    batch_minutes: Optional[int] = None
    quiet_start: Optional[str] = Field(None, max_length=5)
    quiet_end: Optional[str] = Field(None, max_length=5)
    digest_enabled: Optional[bool] = None
    digest_time: Optional[str] = Field(None, max_length=5)
    vip_senders: Optional[Any] = None
    deny_senders: Optional[Any] = None
    important_keywords: Optional[Any] = None
    infra_benign: Optional[Any] = None
    infra_critical: Optional[Any] = None
    infra_agent: Optional[str] = Field(None, max_length=80)
    doc_deadline_days: Optional[int] = None
    infra_daily_dedup: Optional[bool] = None
    funnel_contacts: Optional[bool] = None
    promotion: Optional[bool] = None
    urgent_mail_wakes: Optional[bool] = None
    sensitive_senders: Optional[Any] = None
    digest_senders: Optional[Any] = None
    why_in_push: Optional[bool] = None
    messages_groups: Optional[bool] = None
    messages_cards: Optional[bool] = None
    messages_excluded_rooms: Optional[List[str]] = None
    shadow: Optional[Dict[str, bool]] = None


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return _view(_person(p))


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    fields = req.model_dump(exclude_none=True)
    if uid != engine.infra_user():
        for k in ("infra_benign", "infra_critical", "infra_agent", "infra_daily_dedup"):
            fields.pop(k, None)
        if "sources" in fields:
            fields["sources"].pop("infra", None)
    await prefs.put(uid, fields)
    return _view(uid)


def public(e: Dict[str, Any]) -> Dict[str, Any]:
    """What the log page shows: never the mail body, the payload or a nonce."""
    a = e.get("action") or None
    act = None
    if a:
        act = {k: a.get(k) for k in ("kind", "state", "date", "summary", "verb", "arg", "to", "subject",
                                     "draft", "approval_id", "error", "start", "end", "place",
                                     "excerpt", "calendar", "event_uid", "status", "done", "undoable") if a.get(k) not in (None, "")}
    return {"id": e["id"], "source": e["source"], "title": e["title"], "status": e["status"],
            "rule": e.get("rule") or "", "severity": e.get("severity"), "count": e.get("count", 1),
            "created": e["created"], "updated": e["updated"], "outcome": e.get("outcome") or "",
            "notified": bool(e.get("notified")), "action": act, "shadow": bool(e.get("shadow")),
            "verdict": e.get("verdict") or "", "sender_class": e.get("sender_class") or "",
            "stage": e.get("stage") or 0, "why": funnel.public_why(e.get("why")), "why_text": funnel.why_text(e),
            "feedback": e.get("feedback") or ""}


@router.get("/events")
async def list_events(day: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
                      limit: int = Query(300, ge=1, le=500), shadow: bool = Query(False),
                      p: Principal = Depends(require_principal)):
    uid = _person(p)
    now = time.time()
    if day:
        try:
            d = datetime.fromisoformat(day).replace(tzinfo=engine._tz())
        except ValueError:
            raise ApiError(422, "proactive.day", "day must be YYYY-MM-DD")
        start = d.timestamp()
    else:
        start = engine.day_start(now)
    end = start + 86400
    rows: List[Dict[str, Any]] = store.day_events(uid, start, end, limit)
    if shadow:               # the trial rows, capped apart so they never push real events off the page
        rows += [r for r in reversed(store.shadow_rows(uid, start)) if r["created"] < end][:100]
    chat = handoff.allowed(p) and uid == engine.infra_user()
    events = [{**public(e), "can_chat": True} if chat and e["source"] == "infra" and e["status"] in
              ("queued", "done", "digest", "failed") else public(e) for e in rows]
    return {"day": datetime.fromtimestamp(start, engine._tz()).date().isoformat(),
            "events": events, "stats": engine.stats(uid, min(now, end - 1))}


# ── «Luoghi e tempi» (SPEC §176) ─────────────────────────────────────────────

def _context_view(uid: str) -> Dict[str, Any]:
    c = context.get(uid)
    return {**c, "defaults": context.DEFAULTS, "kinds": list(context.KINDS), "modes": list(context.MODES),
            "limits": {"leave_margin_min": {"min": 0, "max": 60},
                       "radius_m": {"min": context.RADIUS[0], "max": context.RADIUS[1]},
                       "places": context.PLACES_MAX},
            "default_radius": context.DEFAULT_RADIUS, "active": context.active(uid, c),
            "home_configured": context.home_of(c) is not None,
            "router_configured": _router_configured(), "today": context.counters(uid)}


def _router_configured() -> bool:
    from ..config import settings
    return bool(settings().valhalla_url)


class PlaceIn(BaseModel):
    id: Optional[str] = Field(None, max_length=32)
    name: str = Field(..., max_length=60)
    kind: str = Field("other", max_length=10)
    address: Optional[str] = Field("", max_length=200)
    lat: Optional[float] = None
    lon: Optional[float] = None
    radius_m: Optional[int] = None


class ContextIn(BaseModel):
    leave_alerts: Optional[bool] = None
    leave_margin_min: Optional[int] = None
    leave_mode: Optional[str] = Field(None, max_length=12)
    place_triggers: Optional[bool] = None
    shop_reminders: Optional[bool] = None
    home_summary: Optional[bool] = None
    announce_return: Optional[bool] = None
    llm_phrasing: Optional[bool] = None
    places: Optional[List[PlaceIn]] = Field(None, max_length=context.PLACES_MAX)


@router.get("/context")
async def get_context(p: Principal = Depends(require_principal)):
    return _context_view(_person(p))


@router.put("/context")
async def put_context(req: ContextIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    fields = req.model_dump(exclude_none=True)
    if req.places is not None:
        fields["places"] = [x.model_dump(exclude_none=True) for x in req.places]
    await context.put(uid, fields)
    return _context_view(uid)


@router.get("/geofences")
async def get_geofences(p: Principal = Depends(require_principal)):
    """What the phone watches (SPEC §176.2): ids, names, coordinates and radius
    of the person's places and of the next events' places."""
    return context.geofences(_person(p))


class FenceEventIn(BaseModel):
    fence_id: str = Field(..., min_length=2, max_length=40, pattern=r"^[a-z0-9]+$")
    transition: str = Field(..., pattern=r"^(enter|exit)$")


@router.post("/geofence-event")
async def geofence_event(req: FenceEventIn, p: Principal = Depends(require_principal)):
    """One enter / exit from the phone: a place id, never coordinates."""
    return await context.on_fence(_person(p), req.fence_id, req.transition)


@router.get("/shadow")
async def get_shadow(p: Principal = Depends(require_principal)):
    """Counters of the sources in shadow mode (SPEC §226.6): classes and counts, no content."""
    return engine.shadow_report(_person(p))


# ── feedback, suggestions, weekly review (SPEC §226.12-§226.14) ──────────────

class FeedbackIn(BaseModel):
    value: str = Field(..., pattern=r"^(not_urgent|was_urgent|clear)$")


def _owned(eid: str, uid: str) -> Dict[str, Any]:
    e = store.get(eid)
    if e is None or e["user_id"] != uid:
        raise ApiError(404, "proactive.not_found", "event not found")
    return e


@router.post("/events/{eid}/feedback")
async def feedback(eid: str, req: FeedbackIn, p: Principal = Depends(require_principal)):
    """The owner's «Non urgente» / «Era urgente» on a mail or document. It records the label and
    adds the event's FEATURES (class ids, never text) to the golden set; it changes no setting.
    Only this authenticated route creates feedback: message content cannot."""
    uid = _person(p)
    e = _owned(eid, uid)
    if e["source"] not in ("mail", "documents"):
        raise ApiError(409, "proactive.no_feedback", "feedback is for mail and documents")
    now = time.time()
    store.set_feedback(eid, "" if req.value == "clear" else req.value, now)
    if req.value == "clear":
        store.remove_golden(uid, eid)
    else:
        store.add_golden(uid, eid, "U" if req.value == "was_urgent" else "N", funnel.features(e.get("why")),
                         req.value == "was_urgent", now)
    return {"event": public(store.get(eid) or e), "suggestions": suggest.compute(uid, prefs.get(uid), now)}


@router.get("/suggestions")
async def get_suggestions(p: Principal = Depends(require_principal)):
    uid = _person(p)
    return {"suggestions": suggest.compute(uid, prefs.get(uid), time.time())}


class SuggestionIn(BaseModel):
    confirm: bool = False


@router.post("/suggestions/{sid}/accept")
async def accept_suggestion(sid: str, req: SuggestionIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    if not req.confirm:
        raise ApiError(422, "proactive.confirm", "confirm must be true")
    s = await suggest.apply(uid, sid, time.time())
    if s is None:
        raise ApiError(404, "proactive.no_suggestion", "suggestion not found")
    return {"applied": s, "prefs": _view(uid)}


@router.post("/suggestions/{sid}/dismiss")
async def dismiss_suggestion(sid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    suggest.dismiss(uid, sid, time.time())
    return {"suggestions": suggest.compute(uid, prefs.get(uid), time.time())}


REVIEW_N = 30


@router.get("/review")
async def review(p: Principal = Depends(require_principal)):
    """The weekly 30-item review: a stable pseudo-random sample of the last 7 days of mail and
    documents (live and shadow), with what the funnel decided and why. The labels the owner gives
    stay on the server (golden set); no mail text is returned beyond what the log page shows."""
    import hashlib
    uid = _person(p)
    now = time.time()
    week = int(now // (7 * 86400))
    rows = store.sample(uid, now - 7 * 86400)
    rows.sort(key=lambda e: hashlib.sha1(f"{week}|{e['id']}".encode()).hexdigest())
    return {"events": [public(e) for e in rows[:REVIEW_N]], "pool": len(rows),
            "golden": len(store.golden_rows(uid)), "thresholds": {k: prefs.get(uid)[k] for k in prefs.THRESHOLDS}}


@router.get("/stats")
async def get_stats(p: Principal = Depends(require_principal)):
    return engine.stats(_person(p))


class EventIn(BaseModel):
    title: str = Field(..., min_length=1, max_length=120)
    start: str = Field(..., max_length=40)
    end: Optional[str] = Field(None, max_length=40)
    calendar: Optional[str] = Field(None, max_length=120)
    transparent: bool = False          # «Libero» (TRANSP:TRANSPARENT) instead of «Occupato»
    place: Optional[str] = Field(None, max_length=200)     # the event's location (SPEC §362.6)
    notes: Optional[str] = Field(None, max_length=800)     # its description, above the «added by» line


class AcceptIn(BaseModel):
    event: Optional[EventIn] = None
    confirm: bool = False
    draft: Optional[str] = Field(None, max_length=8000)
    card: Optional[Dict[str, str]] = Field(None, max_length=24)     # the edited fields of a message card (SPEC §362.7)


def _mine(eid: str, uid: str) -> Dict[str, Any]:
    e = store.get(eid)
    if e is None or e["user_id"] != uid:
        raise ApiError(404, "proactive.not_found", "event not found")
    if not e.get("action"):
        raise ApiError(409, "proactive.no_action", "this event has no proposal")
    return e


@router.post("/events/{eid}/accept")
async def accept(eid: str, req: AcceptIn, p: Principal = Depends(require_principal)):
    uid = _person(p)
    e = _mine(eid, uid)
    a = dict(e["action"])
    if a.get("kind") == "fix":
        raise ApiError(409, "proactive.use_approval", "a server fix is approved from its approval notification")
    if a.get("state") != "pending":
        raise ApiError(409, "proactive.already", f"this proposal is already {a.get('state')}")
    if not req.confirm:
        raise ApiError(422, "proactive.confirm", "confirm must be true")
    if req.draft is not None and a.get("kind") == "reply":
        a["draft"] = req.draft.strip()[:8000]
    working = {**a, "state": "running"}
    if not store.set_action(eid, working, "pending"):
        raise ApiError(409, "proactive.already", "this proposal was already handled")
    try:
        if str(a.get("kind") or "").startswith("msg_"):
            detail, a = await cards.accept(uid, a, {k: str(v)[:800] for k, v in (req.card or {}).items()})
        elif a.get("kind") == "event":
            detail, a = await _create_event(uid, a, req.event)
        else:
            detail = await (_send_reply(uid, a) if a.get("kind") == "reply" else _create_reminder(uid, a))
    except ApiError as err:
        store.set_action(eid, {**a, "state": "pending", "error": err.message[:200], "error_code": err.code}, "running")
        raise
    except Exception as err:  # noqa: BLE001 - never leave the proposal «running»: every retry and dismiss would be 409
        log.warning("accept: %s", type(err).__name__)
        store.set_action(eid, {**a, "state": "pending", "error": type(err).__name__, "error_code": "proactive.failed"}, "running")
        raise ApiError(500, "proactive.failed", "could not create the event")
    store.set_action(eid, {**a, "state": "accepted", "done": detail[:200]}, "running")
    return {"event": public(store.get(eid) or e), "detail": detail}


class EnrichIn(BaseModel):
    query: str = Field(..., min_length=1, max_length=120)      # what the person sees in the «Luogo» field


_ENRICH_AT: Dict[str, List[float]] = {}


@router.post("/events/{eid}/enrich")
async def enrich_event(eid: str, req: EnrichIn, p: Principal = Depends(require_principal)):
    """«Completa con ERI» (SPEC §362.6): suggestions for the event's location and notes, from the place NAME the person
    sees in the confirmation. One read-only OpenStreetMap lookup, on the person's tap; creates and stores nothing."""
    uid = _person(p)
    e = _mine(eid, uid)
    a = e["action"] or {}
    if a.get("kind") not in ("event", "msg_place") or a.get("state") != "pending":
        raise ApiError(409, "proactive.already", f"this proposal is already {a.get('state')}")
    now = time.time()
    hits = [t for t in _ENRICH_AT.get(uid, []) if now - t < 60]
    if len(hits) >= 10:
        raise ApiError(429, "proactive.rate", "too many lookups, wait a minute")
    _ENRICH_AT[uid] = hits + [now]
    if len(_ENRICH_AT) > 500:
        _ENRICH_AT.clear()
    return {"candidates": await enrich.lookup(req.query)}


@router.post("/events/{eid}/dismiss")
async def dismiss(eid: str, p: Principal = Depends(require_principal)):
    uid = _person(p)
    e = _mine(eid, uid)
    a = dict(e["action"])
    if not store.set_action(eid, {**a, "state": "dismissed"}, "pending"):
        raise ApiError(409, "proactive.already", f"this proposal is already {a.get('state')}")
    return {"event": public(store.get(eid) or e)}


async def _send_reply(uid: str, a: Dict[str, Any]) -> str:
    """The prepared reply, from the mailbox the mail arrived in, as the person
    (their explicit «Invia» on the page is the confirmation)."""
    from .. import himalaya, mailboxes
    acc = next((x for x in await mailboxes.for_user(uid, twins=True) if x.name == a.get("account")), None)
    if acc is None:
        raise ApiError(409, "proactive.mailbox", "the mailbox is no longer available")
    draft = str(a.get("draft") or "").strip()
    if not draft or not himalaya.valid_address(str(a.get("to") or "")):
        raise ApiError(422, "proactive.reply", "nothing to send")
    subj = str(a.get("subject") or "")
    subj = subj if subj.lower().startswith(("re:", "r:")) else f"Re: {subj}"
    msg = himalaya.build_message(acc, [a["to"]], subj, draft, in_reply_to=str(a.get("in_reply_to") or ""),
                                 references=str(a.get("references") or ""))
    try:
        await himalaya.send_raw(acc, msg, authority=himalaya.mint_authority(uid, acc.name, "proposal"))
    except himalaya.SentButNotSaved:
        return f"inviata a {a['to']} (copia in Inviati non salvata)"
    except himalaya.MailError as e:
        raise ApiError(502, "proactive.send", str(e)[:200])
    return f"inviata a {a['to']}"


_calendar_error = cards.calendar_error


async def _create_event(uid: str, a: Dict[str, Any], ev: Optional["EventIn"]):
    """SPEC §362: the person's (possibly edited) confirmation creates the event in one of THEIR OWN
    calendars (never a «Google – …» mirror, never a shared one): an explicit name always."""
    from .. import brain
    opts = await schedule.calendar_options(uid)
    allowed = [o["name"] for o in opts if o["writable"]]
    if not allowed:
        raise ApiError(409, "proactive.no_calendar", "no writable calendar of yours")
    cal = (ev.calendar if ev and ev.calendar else a.get("calendar")) or allowed[0]
    if cal not in allowed:
        if any(o["name"] == cal for o in opts):      # known in advance: no attempt, no half-done write
            raise ApiError(409, "proactive.calendar_read_only", f"calendar «{cal}» is read-only")
        raise ApiError(422, "proactive.calendar", "choose one of your own calendars")
    title = schedule.clean(ev.title if ev else a.get("title"), 120) or "Appuntamento"
    start = schedule.clean(ev.start if ev else a.get("start"), 40)
    end = schedule.clean((ev.end if ev else None) or a.get("end"), 40)
    tz = engine._tz()
    s_dt = rules._dt(start, tz)
    if s_dt is None:
        raise ApiError(422, "proactive.start", "start must be an ISO date-time")
    e_dt = rules._dt(end, tz) if end else None
    if e_dt is None or e_dt <= s_dt:
        e_dt = s_dt + timedelta(hours=1)
    place = enrich.clean_line(ev.place if ev and ev.place is not None else a.get("place"), 200)
    notes = enrich.clean_text(ev.notes, 800) if ev and ev.notes else ""
    description = (notes + "\n\n" if notes else "") + "Aggiunto da ERI Messaggi"
    try:
        created = await brain.calendar_create(uid, {
            "summary": title, "start": s_dt.isoformat(timespec="minutes"),
            "end": e_dt.isoformat(timespec="minutes"), "calendar": cal,
            "location": place, "description": description,
            "transparent": bool(ev.transparent) if ev else False})
    except ApiError as err:
        raise _calendar_error(err, cal)
    uid_ev = str(created.get("uid") or "")
    schedule.remember_calendar(uid, str(a.get("room") or ""), cal)
    a = {**a, "title": title, "start": s_dt.isoformat(), "end": e_dt.isoformat(), "calendar": cal, "event_uid": uid_ev}
    return f"evento creato in «{cal}»", a


class ScheduleIn(BaseModel):
    room_id: str = Field(..., min_length=1, max_length=300)
    room_name: str = Field("", max_length=120)         # the chat's title (a person's name in a 1:1 chat): for a contact card
    is_group: bool = False
    source: str = Field("matrix", pattern="^(matrix|sms_local)$")      # informational (diagnostics), no rule hangs on it
    messages: List[Dict[str, Any]] = Field(..., max_length=8)
    # The phone's own (work) calendar: busy INTERVALS only for that day, never titles; see SPEC §362.
    busy: List[Dict[str, Any]] = Field(default_factory=list, max_length=20)
    work_calendar: bool = False


@router.post("/schedule-card")
async def schedule_card(req: ScheduleIn, p: Principal = Depends(require_principal)):
    """The app sends the last gated messages of ONE open chat; the answer is a card or `card: null`."""
    uid = _person(p)
    msgs = [{"sender": "me" if m.get("sender") == "me" else "them", "text": str(m.get("text") or "")[:500]}
            for m in req.messages]
    return await schedule.evaluate(uid, req.room_id, msgs, is_group=req.is_group, local_busy=req.busy,
                                   work_calendar=req.work_calendar)


@router.post("/message-card")
async def message_card(req: ScheduleIn, p: Principal = Depends(require_principal)):
    """The other cards of the chat (SPEC §362.7): same request as `schedule-card`, asked only when that gave none."""
    uid = _person(p)
    msgs = [{"sender": "me" if m.get("sender") == "me" else "them", "text": str(m.get("text") or "")[:500]}
            for m in req.messages]
    return await cards.evaluate(uid, req.room_id, msgs, is_group=req.is_group, room_name=req.room_name)


@router.get("/schedule-stats")
async def schedule_stats(p: Principal = Depends(require_principal)):
    if _person(p) != engine.infra_user():
        raise ApiError(403, "proactive.owner_only", "diagnostic counters are the install owner's")
    return {"killed": schedule.killed(), "counts": dict(schedule.STATS)}


@router.post("/events/{eid}/chat")
async def resume_chat(eid: str, p: Principal = Depends(require_principal)):
    """«Riprendi in chat» (SPEC §705): the conversation of an infra alert, seeded with what ERI knew;
    created once per event and reused. The owner's only (the same test as the `stato_server` tool);
    off (404) unless `INFRA_CHAT_HANDOFF` is on."""
    if not handoff.enabled():
        raise ApiError(404, "proactive.not_found", "event not found")
    uid = _person(p)
    if uid != engine.infra_user() or not handoff.allowed(p):
        raise ApiError(403, "proactive.owner_only", "resuming an infra alert in a chat is the server owner's")
    e = _owned(eid, uid)
    if e["source"] != "infra" or e.get("shadow") or e["status"] not in ("queued", "done", "digest", "failed"):
        raise ApiError(409, "proactive.no_handoff", "this event cannot be resumed in a chat")
    return handoff.open_chat(uid, e)


@router.post("/events/{eid}/undo")
async def undo(eid: str, p: Principal = Depends(require_principal)):
    """Take back the event a card created (the app offers it for a few seconds)."""
    from .. import brain
    uid = _person(p)
    e = _mine(eid, uid)
    a = dict(e["action"])
    msg = str(a.get("kind") or "").startswith("msg_")
    if a.get("state") != "accepted" or not (msg or (a.get("kind") == "event" and a.get("event_uid"))):
        raise ApiError(409, "proactive.not_undoable", "nothing to undo")
    if not store.set_action(eid, {**a, "state": "undoing"}, "accepted"):
        raise ApiError(409, "proactive.already", "already handled")
    try:
        if msg:
            await cards.undo(uid, a)
        else:
            await brain.calendar_delete(uid, a["event_uid"])
    except ApiError:
        store.set_action(eid, a, "undoing")
        raise
    store.set_action(eid, {**a, "state": "dismissed", "event_uid": ""}, "undoing")
    return {"event": public(store.get(eid) or e)}


async def _create_reminder(uid: str, a: Dict[str, Any]) -> str:
    from .. import brain
    if await brain.calendar_linked(uid) is False:
        raise ApiError(409, "proactive.no_calendar", "no calendar linked")
    ev = await brain.calendar_create(uid, {"summary": str(a.get("summary") or "Scadenza")[:200],
                                           "start": str(a.get("date") or "")[:10], "all_day": True,
                                           "description": f"Da: {str(a.get('doc_title') or '')[:200]}"})
    return f"promemoria creato in «{ev.get('calendar') or 'calendario'}» per il {a.get('date')}"
