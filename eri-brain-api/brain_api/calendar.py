# SPDX-License-Identifier: MPL-2.0
"""CalDAV calendar read/write (/v1/calendar)."""

from brain_core.connectors.caldav import (
    collection_url as _caldav_collection_url,
    collections_home as _caldav_collections_home,
    creds_for as _caldav_creds,
    dav_root as _caldav_dav_root,
    has_calendar as _caldav_has_calendar,
    parse_collections as _caldav_parse_collections,
)
from brain_core import dav as _dav
from brain_core.retrieval import calendar_sources
from brain_core.scopes import labels as _labels
import re
from datetime import datetime, timedelta
from fastapi import APIRouter, HTTPException
from typing import Any, Dict, List, Optional, Tuple
from .config import CALDAV_FAMILY_CALENDARS, CALDAV_OWNER, NC_PASS, NC_URL, NC_USER, SHARED_SCOPE
# A live agenda is a personal service: in this module `norm_user` authorises a person's SERVICES
# (the person, their groups, administrators, service credentials), not the broader data scope a
# `reader` grant opens (README: access to a person's services is not a grant).
from .identity import _actor, merge_scopes, require_service_user as norm_user, service_config
from .models import CalendarEventCreate, CalendarEventUpdate
from .swr import invalidate as swr_invalidate
from . import pim_client as _pim

router = APIRouter()

def _caldav_shared_borrowed(user: str) -> bool:
    """`user` is the shared scope that reads the allowlisted collections
    of CALDAV_OWNER's calendar (it has none of its own)."""
    return (CALDAV_OWNER != SHARED_SCOPE and _labels.shared_calendar_borrowed(
        user, shared_scope=SHARED_SCOPE, allowlist=CALDAV_FAMILY_CALENDARS,
        shared_has_own=bool(service_config(SHARED_SCOPE, "caldav"))))

def _cal_only(owner: str):
    """Filter on a calendar's collections: the allowlist if `owner` borrows it,
    otherwise None (all)."""
    return CALDAV_FAMILY_CALENDARS if _caldav_shared_borrowed(owner) else None

def _caldav_creds_for(user: str) -> tuple:
    """(url, user, password) of `user`'s OWN calendar.

    The rule lives in brain_core (`connectors/caldav.creds_for`) because
    eri-brain-ingest uses it too: if the two services wrote it twice and diverged,
    the ingest would index one user's calendar and /v1/ask would read
    another's, without anything raising an error.
    """
    u = (user or "").strip().lower()
    if _caldav_shared_borrowed(u):
        # The owner's credentials; `_cal_only` then restricts to the
        # allowlisted collections. calendar_sources deduplicates by credentials,
        # so the owner themselves still sees them as their own.
        return _caldav_creds_for(CALDAV_OWNER)
    cfg = service_config(u, "caldav")
    # Whoever has not linked a calendar has none, even if they have Nextcloud
    # credentials that would work: `_caldav_has_calendar` keeps the set
    # identical to what the ingest indexes. See its docstring — on
    # this brain the shortcut would attribute `family`'s calendar to `alice`.
    if not _caldav_has_calendar(u, cfg, CALDAV_OWNER):
        return ("", "", "")
    return _caldav_creds(u, cfg, service_config(u, "nextcloud"),
                         (NC_URL, NC_USER, NC_PASS), CALDAV_OWNER)

_CALDAV_PROPFIND = (
    '<d:propfind xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
    '<d:prop><d:resourcetype/><d:displayname/><cs:getctag/></d:prop></d:propfind>')


# What the person may do with each collection: the standard `current-user-privilege-set` (RFC 3744) and, for an ICS
# subscription, the `subscribed` resource type. Asked in a SEPARATE PROPFIND so the enumeration above, shared with the
# ingest, does not change.
_CALDAV_PROPFIND_ACL = (
    '<d:propfind xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
    '<d:prop><d:resourcetype/><d:current-user-privilege-set/></d:prop></d:propfind>')
_ACL_RESP_RE = re.compile(r"<(?:\w+:)?response[^>]*>(.*?)</(?:\w+:)?response>", re.S | re.I)
_ACL_HREF_RE = re.compile(r"<(?:\w+:)?href[^>]*>([^<]*)</(?:\w+:)?href>", re.I)
_ACL_PRIV_RE = re.compile(r"<(?:\w+:)?(write|write-content|bind|all)\b", re.I)
_ACL_PRIVSET_RE = re.compile(r"<(?:\w+:)?current-user-privilege-set\b", re.I)


def _href_key(href: str) -> str:
    from urllib.parse import unquote, urlsplit
    return unquote(urlsplit((href or "").strip()).path).rstrip("/")


def parse_calendar_access(xml: str) -> Dict[str, Tuple[Optional[bool], str]]:
    """{collection path: (writable, reason)} from a PROPFIND of `_CALDAV_PROPFIND_ACL`.

    `writable` is None when the server did not say (no privilege set): callers fail OPEN, as before. `reason` is
    `subscribed` (an ICS feed: read-only by nature) or `read_only` (a share without write rights) or empty.
    """
    out: Dict[str, Tuple[Optional[bool], str]] = {}
    for resp in _ACL_RESP_RE.findall(xml or ""):
        href = next(iter(_ACL_HREF_RE.findall(resp)), "")
        if not href:
            continue
        if re.search(r"<(?:\w+:)?subscribed\b", resp, re.I):
            out[_href_key(href)] = (False, "subscribed")
        elif _ACL_PRIVSET_RE.search(resp):
            can = bool(_ACL_PRIV_RE.search(resp))
            out[_href_key(href)] = (can, "" if can else "read_only")
        else:
            out[_href_key(href)] = (None, "")
    return out


def _caldav_access(creds: tuple, only=None) -> Dict[str, Tuple[Optional[bool], str]]:
    """Best effort: any failure is «unknown» (empty), never an error of the listing."""
    import httpx as _httpx
    url, user, password = creds
    try:
        _dav.ensure("caldav", url, user, password)
        home, _origin = _caldav_collections_home(url, user)
        r = _httpx.request("PROPFIND", home, content=_CALDAV_PROPFIND_ACL, auth=(user, password),
                           headers={"Depth": "1", "Content-Type": "application/xml"}, timeout=15)
        return parse_calendar_access(r.text) if r.status_code < 400 else {}
    except Exception as e:  # noqa: BLE001
        print(f"calendar: access probe failed ({type(e).__name__})")
        return {}


def _caldav_calendars(creds: Optional[tuple] = None, only=None):
    """The calendars of an agenda (sync — call only from sync endpoints, FastAPI
    runs them in the threadpool).

    Missing `creds` = the compose credentials, i.e. the behavior
    the /v1/calendar/* endpoints had before the calendar became
    per-user. /v1/ask instead passes those of whoever asks the question.

    Collections are enumerated by HREF, with a PROPFIND, and no longer with
    `client.principal().calendars()`. This is not a stylistic detail: python-caldav
    rebuilds each calendar's URL from its display name, and for a name that
    contains characters to be encoded it produces a URL the server cannot resolve.
    Google Calendar imports, for example, answered **404** on every
    `search()`, other calendars did not: their events silently vanished,
    because `_calendar_events` puts the error in `calendar_errors` and answers
    200 anyway. See `brain_core.connectors.caldav.parse_collections` for the exact
    encoding; it is the same enumeration the ingest has always done, and it is the
    reason the ingest has always indexed those two calendars.
    """
    import caldav
    import httpx as _httpx
    url, user, password = creds if creds is not None else (NC_URL, NC_USER, NC_PASS)
    if not (url and user and password):
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    _dav.ensure("caldav", url, user, password)          # RFC 6764; None = the legacy rule applies
    client = caldav.DAVClient(url=_caldav_dav_root(url, user),
                              username=user, password=password)
    home, origin = _caldav_collections_home(url, user)
    r = _httpx.request("PROPFIND", home, content=_CALDAV_PROPFIND, auth=(user, password),
                       headers={"Depth": "1", "Content-Type": "application/xml"}, timeout=30)
    if r.status_code >= 400:
        raise HTTPException(502, f"CalDAV PROPFIND {home}: HTTP {r.status_code}")
    # Without a display name they are not calendars that can be shown or selected by name
    # (inbox, outbox, trashbin): this is the same filter as before, moved here.
    # `only`: allowlist of the shared collections (see `_cal_only`). None =
    # all; a set = only those that appear in it by name or URI.
    return [caldav.Calendar(client=client, url=_caldav_collection_url(href, origin), name=name)
            for href, name, _ctag in _caldav_parse_collections(r.text, home)
            if name and (only is None or _labels.collection_is_shared(href, name, only))]


def _caldav_sources(user_id: str) -> List[Tuple[str, tuple]]:
    """[(owner, credentials)] of the agendas readable by `user_id`.

    The exact same resolution as the `calendar` layer of /v1/ask — `merge_scopes`
    plus `creds_for`, deduplicated — and for the same reason: until 2026-09-03
    the /v1/calendar/* and /v1/today endpoints read the compose's NC_*
    WHOEVER the user was. Bob's dashboard showed `family`'s agenda
    as if it were his own, and his personal calendar appeared
    nowhere. No exception, no log, HTTP 200: the defect is
    entirely in the response.

    The order matters and is not random: the requester is always first (it is
    the invariant of `merge_scopes`), so writes — which must land on
    ONE agenda only — go to their own if they have one, and to the shared one only if
    they have none. Before this change they always landed on the shared one.
    """
    # A live agenda is a personal service: the scopes the caller only READS through a
    # `reader` grant stay out, for reading and for writing (README: access to a person's
    # services is not a grant). Own, group and owned-agent scopes are kept.
    scopes = merge_scopes((user_id or "").strip().lower())
    try:
        act = _actor()
    except HTTPException:
        act = None      # no request (internal caller): `user_id` was authorised by whoever called
    if act is not None:
        scopes = [u for u in scopes if act.can_write(u)]
    return calendar_sources(scopes, _caldav_creds_for)

# ── Nextcloud calendar proxy (CalDAV read/write) ─────────────────────────────
# Sync endpoints on purpose: python-caldav is sync, FastAPI threadpools them.

def _cal_local_tz():
    return datetime.now().astimezone().tzinfo

def _cal_bound(s: str, tz) -> datetime:
    """A range bound: a NAIVE value (a date, or a date-time without offset) is read in the container's zone, as it always
    was; a value that carries an offset or `Z` keeps it. Until 2026-12 every bound was `.replace(tzinfo=tz)`, which
    silently re-labelled `10:00+05:00` as `10:00` local: a caller that sent offsets got the wrong window and no error."""
    d = datetime.fromisoformat(s.strip().replace("Z", "+00:00"))
    return d.replace(tzinfo=tz) if d.tzinfo is None else d


def _cal_parse_when(s: str, all_day: bool):
    from datetime import date as _date
    s = (s or "").strip()
    if all_day or len(s) <= 10:
        return _date.fromisoformat(s[:10])
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=_cal_local_tz()) if dt.tzinfo is None else dt

def _cal_norm_vevent(comp, cal_name: str) -> Dict[str, Any]:
    def _txt(k):
        v = comp.get(k)
        return str(v) if v is not None else ""
    dtstart, dtend = comp.get("DTSTART"), comp.get("DTEND")
    all_day = bool(dtstart is not None and not isinstance(dtstart.dt, datetime))
    def _iso(d):
        return d.dt.isoformat() if d is not None else ""
    return {"uid": _txt("UID"), "calendar": cal_name, "summary": _txt("SUMMARY"),
            "start": _iso(dtstart), "end": _iso(dtend), "all_day": all_day,
            "location": _txt("LOCATION"), "description": _txt("DESCRIPTION"),
            # TRANSP:TRANSPARENT = «Mostra come: Libero» (also what the Google mirror writes): not busy.
            "transparent": _txt("TRANSP").upper() == "TRANSPARENT"}

def _cal_find_event(uid: str, user_id: str):
    """The event and the calendar that contains it, searching ALL the agendas
    readable by `user_id` and not only the first.

    Editing or deleting must be able to act on an appointment of the shared
    calendar even when the person doing it has their own agenda: searching only
    the write agenda would give a 404 on an event the user is looking at.
    """
    for _owner, creds in _caldav_sources(user_id):
        for cal in _caldav_calendars(creds, only=_cal_only(_owner)):
            try:
                return cal.event_by_uid(uid), cal
            except Exception:
                continue
    raise HTTPException(404, f"event '{uid}' not found in any calendar",
                        headers={"X-Error-Code": "calendar.event_not_found"})

def _cal_pick_calendar(user_id: str, name: Optional[str], owner: Optional[str] = None):
    """The calendar on which to create an event for `user_id`.

    With a name, it searches all readable agendas: an event can legitimately
    be born on the shared calendar. Without a name the first agenda wins,
    which for `_caldav_sources` is the writer's OWN — before 2026-09-03
    it was always the compose's, even for those who had their own.
    """
    src = _caldav_sources(user_id)
    if not src:
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    if owner:
        # A calendar is identified by (owner, name): with the owner named, ONLY that agenda is searched, so a missing
        # name is a 404 and never a silent landing on another agenda's calendar of the same name.
        want = owner.strip().lower()
        src = [(o, c) for o, c in src if (o or "").strip().lower() == want]
    for _owner, creds in src:
        cals = _caldav_calendars(creds, only=_cal_only(_owner))
        if not name:
            if cals:
                return cals[0]
            continue
        hit = next((c for c in cals if c.name == name), None)
        if hit is not None:
            return hit
    raise HTTPException(404, f"calendar '{name}' not found",
                        headers={"X-Error-Code": "calendar.not_found"})

@router.get("/v1/calendar/calendars")
def calendar_list_calendars(user_id: str = ""):
    u = norm_user(user_id)
    if _pim.on("calendar"):
        return _pim.call_sync(_actor(), "GET", "/v1/calendar/calendars", params={"user_id": u})
    sources = _caldav_sources(u)
    # 503 and not an empty list: «you have no calendar» and «you have no
    # CONFIGURED calendar» read the same in the UI, and the second is a
    # problem to fix, not a normal state.
    if not sources:
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    out = []
    for owner, creds in sources:
        # `owner` on the calendar, not just the name: two agendas can have two
        # calendars with the same display name, and without the owner the UI
        # could not tell them apart nor say which one is shared.
        access = _caldav_access(creds) if creds else {}
        for c in _caldav_calendars(creds, only=_cal_only(owner)):
            writable, why = access.get(_href_key(str(c.url)), (None, ""))
            # `writable: null` = unknown (the server gave no privileges): callers treat it as writable, as before.
            out.append({"name": c.name, "url": str(c.url), "owner": owner, "writable": writable, "read_only_reason": why})
    return {"calendars": out}

def _calendar_events(start: Optional[str] = None, end: Optional[str] = None,
                     calendar: Optional[str] = None,
                     creds: Optional[tuple] = None, only=None):
    """Normalized events in the range (default today-7 → +30 days), recurrences expanded.

    Separate from the endpoint because `creds` cannot be a query parameter:
    it is the entry point for /v1/ask, which must read the calendar of WHOEVER ASKS
    THE QUESTION and not the compose's. With `creds=None` the behavior is
    identical to before.
    """
    tz = _cal_local_tz()
    d_start = _cal_bound(start, tz) if start else datetime.now(tz) - timedelta(days=7)
    d_end = _cal_bound(end, tz) if end else datetime.now(tz) + timedelta(days=30)
    out, cal_errors = [], []
    for cal in _caldav_calendars(creds, only=only):
        if calendar and cal.name != calendar:
            continue
        try:
            for ev in cal.search(start=d_start, end=d_end, event=True, expand=True):
                for comp in ev.icalendar_instance.walk("VEVENT"):
                    out.append(_cal_norm_vevent(comp, cal.name))
        except Exception as e:
            cal_errors.append(f"{cal.name}: {e}")
    out.sort(key=lambda x: x["start"])
    res: Dict[str, Any] = {"start": d_start.isoformat(), "end": d_end.isoformat(),
                           "count": len(out), "events": out}
    if cal_errors:
        res["calendar_errors"] = cal_errors
    return res

def _calendar_events_scoped(user_id: str, start: Optional[str] = None,
                            end: Optional[str] = None, calendar: Optional[str] = None,
                            calendar_owner: Optional[str] = None):
    """The events of ALL the agendas readable by `user_id`, in a single list.

    It is the entry point of the endpoints and of /v1/today. `_calendar_events` stays at one
    agenda at a time because /v1/ask queries them in parallel and marks each
    event with its own owner; here the agendas are few (one or two) and
    serial, inside an endpoint that already runs in the threadpool.
    """
    if _pim.on("calendar"):
        return _pim.call_sync(_actor(), "GET", "/v1/calendar/events",
                              params={"start": start, "end": end, "calendar": calendar,
                                      "user_id": user_id, "calendar_owner": calendar_owner})
    sources = _caldav_sources(user_id)
    if not sources:
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    if calendar_owner:
        want = calendar_owner.strip().lower()
        sources = [(o, c) for o, c in sources if (o or "").strip().lower() == want]
    events: List[Dict[str, Any]] = []
    errors: List[str] = []
    res: Dict[str, Any] = {}
    for owner, creds in sources:
        r = _calendar_events(start=start, end=end, calendar=calendar, creds=creds,
                             only=_cal_only(owner))
        res = {"start": r["start"], "end": r["end"]}
        events.extend({**ev, "owner": owner} for ev in r.get("events", []))
        errors.extend(f"{owner}: {e}" for e in r.get("calendar_errors", []))
    events.sort(key=lambda x: x["start"])
    res.update({"count": len(events), "events": events,
                "users": [o for o, _ in sources]})
    if errors:
        res["calendar_errors"] = errors
    return res

@router.get("/v1/calendar/events")
def calendar_list_events(start: Optional[str] = None, end: Optional[str] = None,
                         calendar: Optional[str] = None,
                         user_id: str = "", calendar_owner: Optional[str] = None):
    """Normalized events in the range (default today-7 → +30 days), recurrences expanded.

    `user_id` has no harmless default: without it, this endpoint read the compose's NC_*
    for everyone, and a second user's dashboard showed the shared
    agenda as their own.
    """
    return _calendar_events_scoped(norm_user(user_id), start=start, end=end,
                                   calendar=calendar, calendar_owner=calendar_owner)

_READ_ONLY_HINTS = ("403", "405", "forbidden", "not allowed", "read-only", "readonly", "read only", "permission")


def _cal_write_error(e: Exception, name: str) -> HTTPException:
    """A refused CalDAV write, with a code the callers can act on (SPEC §362.4).

    A subscribed (ICS) calendar or a calendar shared read-only answers the PUT with 403/405; python-caldav
    raises its own class and, unhandled, that was a bare HTTP 500 that told the app nothing. 409 + `calendar.read_only`
    means «pick another calendar»; anything else is 502 `calendar.write_failed` («try again»).
    """
    # by class NAME (the whole MRO): python-caldav's AuthorizationError is the refusal, and its module is not
    # importable everywhere this runs (tests)
    if any(c.__name__ == "ConsistencyError" for c in type(e).__mro__):      # python-caldav's no_overwrite: the UID is taken
        return HTTPException(409, f"an event with this uid already exists in '{name}'",
                             headers={"X-Error-Code": "calendar.uid_exists"})
    refused = any(c.__name__ == "AuthorizationError" for c in type(e).__mro__)
    text = f"{type(e).__name__} {e}".lower()
    if refused or any(h in text for h in _READ_ONLY_HINTS):
        return HTTPException(409, f"calendar '{name}' is read-only",
                             headers={"X-Error-Code": "calendar.read_only"})
    print(f"calendar: write to '{name}' failed ({type(e).__name__})")
    return HTTPException(502, f"calendar '{name}' did not accept the event",
                         headers={"X-Error-Code": "calendar.write_failed"})


def _refuse_guests_without_pim(req) -> None:
    """Guests, linked people and invitations exist only on the native calendar. On the suite server they would be dropped, or worse:
    that server schedules by itself and would send the invitations. So they are refused, not silently ignored."""
    series = [getattr(req, k, None) for k in ("transparent", "rrule", "scope", "recurrence_id")]
    if isinstance(req, CalendarEventUpdate) and any(v is not None for v in series):
        raise HTTPException(422, "series edits (rule, free/busy, one occurrence) need the native calendar (CALENDAR_BACKEND=pim)",
                            headers={"X-Error-Code": "calendar.series_edit_needs_native"})
    if isinstance(req, CalendarEventCreate) and req.rrule and ("BYDAY=" in req.rrule or "UNTIL=" in req.rrule):
        raise HTTPException(422, "a repeat rule with weekdays or an end date needs the native calendar (CALENDAR_BACKEND=pim)",
                            headers={"X-Error-Code": "calendar.rrule_needs_native"})
    if req.attendees or req.linked_people or req.send_invitations or req.organizer:
        raise HTTPException(422, "guests, linked people and invitations need the native calendar (CALENDAR_BACKEND=pim)",
                            headers={"X-Error-Code": "calendar.guests_need_native"})


@router.post("/v1/calendar/events")
def calendar_create_event(req: CalendarEventCreate):
    if not _pim.on("calendar"):
        _refuse_guests_without_pim(req)
    if _pim.on("calendar"):
        req.user_id = norm_user(req.user_id)
        out = _pim.call_sync(_actor(), "POST", "/v1/calendar/events", body=req.model_dump(exclude_none=True))
        swr_invalidate(f"today:{req.user_id}:events")
        return out
    if req.calendar_owner:
        cal = _cal_pick_calendar(norm_user(req.user_id), req.calendar, owner=req.calendar_owner)
    else:
        cal = _cal_pick_calendar(norm_user(req.user_id), req.calendar)
    dtstart = _cal_parse_when(req.start, req.all_day)
    if req.end:
        dtend = _cal_parse_when(req.end, req.all_day)
    elif req.all_day:
        dtend = dtstart + timedelta(days=1)   # DTEND is exclusive for all-day events
    else:
        dtend = dtstart + timedelta(hours=1)
    kwargs: Dict[str, Any] = {"summary": req.summary, "dtstart": dtstart, "dtend": dtend}
    if req.location: kwargs["location"] = req.location
    if req.description: kwargs["description"] = req.description
    # Free/busy on the event itself: «Libero» is TRANSPARENT, the default (opaque) is busy.
    if req.transparent:
        kwargs["transp"] = "TRANSPARENT"
    if req.rrule:
        kwargs["rrule"] = dict(part.split("=", 1) for part in req.rrule.split(";"))
    if req.uid:
        # The caller chose the UID: an existing event with it is refused, never overwritten (a retry of a timed-out
        # write reads the event with GET /v1/calendar/events/{uid} instead of clobbering whatever holds that UID).
        kwargs["uid"] = req.uid
        kwargs["no_overwrite"] = True
    try:
        ev = cal.save_event(**kwargs)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - python-caldav raises its own classes; say WHY, not a bare 500
        raise _cal_write_error(e, cal.name)
    swr_invalidate(f"today:{norm_user(req.user_id)}:events")
    comp = ev.icalendar_component
    if req.alarm_minutes is not None:
        _cal_add_alarm(ev, comp, req.summary, req.alarm_minutes)
    return _cal_norm_vevent(comp, cal.name)


def _cal_add_alarm(ev, comp, summary: str, minutes: int) -> bool:
    """Add a DISPLAY alarm `minutes` before the start. Best effort: the event
    exists anyway, a server that refuses alarms keeps it without one."""
    try:
        from icalendar import Alarm
        a = Alarm()
        a.add("ACTION", "DISPLAY")
        a.add("DESCRIPTION", summary or "Promemoria")
        a.add("TRIGGER", timedelta(minutes=-int(minutes)))
        comp.add_component(a)
        ev.save()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"calendar: allarme non aggiunto all evento ({type(e).__name__})")
        return False

@router.get("/v1/calendar/events/{uid}")
def calendar_get_event(uid: str, user_id: str = ""):
    """One event by UID (any readable agenda), normalized like the list. 404 `calendar.event_not_found`."""
    if _pim.on("calendar"):
        return _pim.call_sync(_actor(), "GET", f"/v1/calendar/events/{_pim.seg(uid)}", params={"user_id": norm_user(user_id)})
    ev, cal = _cal_find_event(uid, norm_user(user_id))
    return _cal_norm_vevent(ev.icalendar_component, cal.name)


@router.patch("/v1/calendar/events/{uid}")
def calendar_update_event(uid: str, req: CalendarEventUpdate):
    if not _pim.on("calendar"):
        _refuse_guests_without_pim(req)
    if _pim.on("calendar"):
        req.user_id = norm_user(req.user_id)
        out = _pim.call_sync(_actor(), "PATCH", f"/v1/calendar/events/{_pim.seg(uid)}", body=req.model_dump(exclude_none=True))
        swr_invalidate(f"today:{req.user_id}:events")
        return out
    ev, cal = _cal_find_event(uid, norm_user(req.user_id))
    comp = ev.icalendar_component
    cur_all_day = bool(comp.get("DTSTART") is not None
                       and not isinstance(comp.get("DTSTART").dt, datetime))
    all_day = req.all_day if req.all_day is not None else cur_all_day
    for key, val in (("SUMMARY", req.summary), ("LOCATION", req.location),
                     ("DESCRIPTION", req.description)):
        if val is not None:
            comp.pop(key, None)
            if val != "":
                comp.add(key, val)
    if req.start is not None or req.all_day is not None:
        start_src = req.start or (comp.get("DTSTART").dt.isoformat() if comp.get("DTSTART") else "")
        comp.pop("DTSTART", None)
        comp.add("DTSTART", _cal_parse_when(start_src, all_day))
    if req.end is not None or req.all_day is not None:
        end_src = req.end or (comp.get("DTEND").dt.isoformat() if comp.get("DTEND") else "")
        if end_src:
            comp.pop("DTEND", None)
            comp.add("DTEND", _cal_parse_when(end_src, all_day))
    try:
        ev.save()
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - a refused write says why (same codes as the create)
        raise _cal_write_error(e, cal.name)
    swr_invalidate(f"today:{norm_user(req.user_id)}:events")
    return _cal_norm_vevent(comp, cal.name)

@router.delete("/v1/calendar/events/{uid}")
def calendar_delete_event(uid: str, user_id: str = ""):
    if _pim.on("calendar"):
        u = norm_user(user_id)
        out = _pim.call_sync(_actor(), "DELETE", f"/v1/calendar/events/{_pim.seg(uid)}", params={"user_id": u})
        swr_invalidate(f"today:{u}:events")
        return out
    ev, cal = _cal_find_event(uid, norm_user(user_id))
    ev.delete()
    swr_invalidate(f"today:{norm_user(user_id)}:events")
    return {"deleted": uid, "calendar": cal.name}
