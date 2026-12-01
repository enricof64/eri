# SPDX-License-Identifier: AGPL-3.0-only
"""Google Calendar events -> ONE iCalendar object per series (SPEC §310.7).

Rules the CalDAV side forces (Sabre/Nextcloud):

* A recurring event and its exceptions are ONE resource: same UID, exceptions as extra
  VEVENTs with RECURRENCE-ID. A duplicate UID in another resource is rejected.
* NO ORGANIZER and NO ATTENDEE properties: Nextcloud's scheduling plugin would e-mail
  invitations or replies to real people. Attendees are plain text in DESCRIPTION.
* Cancelled instances of a recurring event become EXDATEs of the master. An exception
  whose master we cannot see (shared calendars) is written as a standalone event.
* Deterministic output (DTSTAMP = Google's `updated`), so an unchanged event hashes the
  same and is never re-pushed.
* Time zones: TZID plus a VTIMEZONE (icalendar `add_missing_timezones`), never UTC-only
  for a zoned event, so a recurrence survives DST.
"""
import hashlib
import html
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

from icalendar import Alarm, Calendar, Event

PRODID = "-//ERI//Google calendar mirror//EN"
# Two-way pairs: everything we append to DESCRIPTION (organiser, attendees, links) comes after this
# line, so the canonical form (google_canon) can cut it off and a person's own text is never
# confused with it.
FOOTER_MARK = "\u2014 Google (ERI) \u2014"


def series_id_of(ev: Dict[str, Any]) -> str:
    return str(ev.get("recurringEventId") or ev["id"])


def filename_for(series_id: str) -> str:
    return "g-" + hashlib.sha256(series_id.encode()).hexdigest()[:32] + ".ics"


def _when(d: Dict[str, Any]):
    """Google start/end object -> date (all day) or datetime (aware)."""
    if not d:
        return None
    if d.get("date"):
        return date.fromisoformat(d["date"])
    raw = str(d.get("dateTime") or "")
    if not raw:
        return None
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    tz = d.get("timeZone")
    if tz:
        try:
            return dt.astimezone(ZoneInfo(tz))
        except Exception:                                   # unknown zone name: keep the instant
            pass
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _stamp(ev: Dict[str, Any]) -> datetime:
    raw = str(ev.get("updated") or ev.get("created") or "")
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return datetime(2000, 1, 1, tzinfo=timezone.utc)


_TAG = re.compile(r"<[^>]{1,500}>")
_BR = re.compile(r"(?i)<\s*(br|/p|/div|/li)\s*/?>")


def _plain(text: str) -> str:
    """Google descriptions may be HTML (`<b>`, `<a href>`, `<br>`): Nextcloud shows raw text."""
    if "<" not in text:
        return text.strip()
    text = _BR.sub("\n", text)
    text = re.sub(r"(?is)<a\s+[^>]*href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", r"\2 (\1)", text)
    return html.unescape(_TAG.sub("", text)).strip()


def _description(ev: Dict[str, Any], marked: bool = False) -> str:
    parts = [_plain(str(ev.get("description") or ""))]
    extra = []
    org = ev.get("organizer") or {}
    if org and not org.get("self"):
        extra.append("Organizer: " + (org.get("displayName") or org.get("email") or ""))
    att = [(a.get("displayName") or "") + (f" <{a['email']}>" if a.get("email") else "")
           for a in ev.get("attendees") or [] if not a.get("resource")]
    att = [a.strip() for a in att if a.strip()]
    if att:
        extra.append("Attendees: " + ", ".join(att[:50]) + (" …" if len(att) > 50 else ""))
    if ev.get("hangoutLink"):
        extra.append("Video call: " + str(ev["hangoutLink"]))
    for ep in ((ev.get("conferenceData") or {}).get("entryPoints") or [])[:1]:
        if ep.get("uri") and ep["uri"] != ev.get("hangoutLink"):
            extra.append("Video call: " + str(ep["uri"]))
    if ev.get("htmlLink"):
        extra.append("Google Calendar: " + str(ev["htmlLink"]))
    if marked and extra:
        extra.insert(0, FOOTER_MARK)
    return "\n\n".join(p for p in (parts[0], "\n".join(extra)) if p)


def _alarms(ev: Dict[str, Any]) -> List[Alarm]:
    out = []
    for r in ((ev.get("reminders") or {}).get("overrides") or [])[:5]:
        try:
            minutes = int(r.get("minutes"))
        except (TypeError, ValueError):
            continue
        a = Alarm()
        a.add("action", "DISPLAY")
        a.add("description", "Reminder")
        a.add("trigger", timedelta(minutes=-minutes))
        out.append(a)
    return out


def _vevent(ev: Dict[str, Any], uid: str, recurrence_id=None, marked: bool = False) -> Optional[Event]:
    start, end = _when(ev.get("start")), _when(ev.get("end"))
    if start is None:
        return None
    e = Event()
    e.add("uid", uid)
    e.add("dtstamp", _stamp(ev))
    e.add("summary", str(ev.get("summary") or "(no title)"))
    e.add("dtstart", start)
    if end is not None and end != start:
        e.add("dtend", end)
    elif isinstance(start, date) and not isinstance(start, datetime):
        e.add("dtend", start + timedelta(days=1))
    if recurrence_id is not None:
        e.add("recurrence-id", recurrence_id)
    desc = _description(ev, marked)
    if marked:
        e.add("x-eri-google-id", str(ev.get("id") or ""))
    if desc:
        e.add("description", desc)
    if ev.get("location"):
        e.add("location", str(ev["location"]))
    e.add("status", {"tentative": "TENTATIVE", "cancelled": "CANCELLED"}.get(ev.get("status"), "CONFIRMED"))
    if ev.get("transparency") == "transparent":
        e.add("transp", "TRANSPARENT")
    if ev.get("visibility") in ("private", "confidential"):
        e.add("class", "PRIVATE")
    if ev.get("sequence"):
        e.add("sequence", int(ev["sequence"]))
    if ev.get("updated"):
        e.add("last-modified", _stamp(ev))
    for a in _alarms(ev):
        e.add_component(a)
    return e


def _recurrence(e: Event, lines: Iterable[str]) -> None:
    """RRULE / EXDATE / RDATE lines as Google sends them (`EXDATE;TZID=…:2026…`)."""
    keep = [ln for ln in lines if ln.split(":", 1)[0].split(";", 1)[0].upper() in ("RRULE", "EXDATE", "RDATE")]
    if not keep:
        return
    try:
        comp = Event.from_ical("BEGIN:VEVENT\r\n" + "\r\n".join(keep) + "\r\nEND:VEVENT\r\n")
    except Exception:                                       # a rule we cannot read: mirror it as a single event
        return
    for name in comp.keys():
        e[name] = comp[name]


def series_events(events: List[Dict[str, Any]], marked: bool = False, uid: str = "") -> List[Event]:
    """VEVENTs for ONE series (all rows sharing `series_id_of`). `marked` (two-way pairs) adds
    the footer mark and `X-ERI-GOOGLE-ID`; `uid` keeps the UID of an object that started life in
    Nextcloud (a UID is never rewritten on an existing object)."""
    master = next((x for x in events if x.get("recurrence") and not x.get("recurringEventId")), None)
    uid_master = uid or (str(master.get("iCalUID") or f"{master['id']}@google.com") if master else "")
    out: List[Event] = []
    cancelled: List[Any] = []
    exceptions: List[Tuple[Dict[str, Any], Any]] = []
    for ev in events:
        if ev is master:
            continue
        if master and ev.get("recurringEventId"):
            orig = _when(ev.get("originalStartTime"))
            if ev.get("status") == "cancelled":
                if orig is not None:
                    cancelled.append(orig)
            elif orig is not None:
                exceptions.append((ev, orig))
            continue
        if ev.get("status") == "cancelled":
            continue
        uid_ev = uid or (f"{ev['id']}@google.com" if ev.get("recurringEventId") else
                         str(ev.get("iCalUID") or f"{ev['id']}@google.com"))
        v = _vevent(ev, uid_ev, marked=marked)
        if v is not None:
            out.append(v)
    if master and master.get("status") != "cancelled":
        m = _vevent(master, uid_master, marked=marked)
        if m is not None:
            _recurrence(m, master.get("recurrence") or [])
            for c in cancelled:
                m.add("exdate", c)
            out.insert(0, m)
            for ev, orig in exceptions:
                x = _vevent(ev, uid_master, recurrence_id=orig, marked=marked)
                if x is not None:
                    out.append(x)
    return out


def build_series(events: List[Dict[str, Any]], marked: bool = False, uid: str = "") -> Optional[str]:
    """The .ics text for one series, or None when nothing live is left (delete it)."""
    vevents = series_events(events, marked, uid)
    if not vevents:
        return None
    cal = Calendar()
    cal.add("prodid", PRODID)
    cal.add("version", "2.0")
    for v in vevents:
        cal.add_component(v)
    cal.add_missing_timezones()
    return cal.to_ical().decode("utf-8")


def digest(ics: str) -> str:
    return hashlib.sha256(ics.encode()).hexdigest()
