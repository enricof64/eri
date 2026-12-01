# SPDX-License-Identifier: AGPL-3.0-only
"""Canonical, SEMANTIC form of a calendar series (SPEC §310, two-way sync).

Why this exists: Nextcloud re-serialises every ICS it stores (line folding, property order,
VTIMEZONE blocks, X- properties, `Z` versus TZID, DTSTAMP/LAST-MODIFIED). A tool that compares
bytes sees a «change» in every event and writes them all back to Google. Here a change is
ALWAYS `canonical(side) != canonical(last synced)`, and the canonical form carries only the
meaningful fields:

    summary, description (without our appended footer), location, start/end (all-day or an
    instant, plus the time zone name for recurring events), status, transparency, visibility,
    reminders (minutes before), RRULE / RDATE / EXDATE, and per-instance exceptions.

Attendees, organiser and links are NOT part of it: they flow Google -> Nextcloud only, as text,
and are tracked in a separate `extra` dict (so a re-invite or a scheduling e-mail is impossible).
Everything is plain JSON-able data, so it can be stored and diffed.
"""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

from icalendar import Calendar, Event, vRecur

from . import google_ics as gics

EDITABLE_ROLES = ("owner", "writer")
SENTINEL = object()
EVENT_KEYS = ("summary", "description", "location", "start", "end", "tz", "status", "transp",
              "visibility", "reminders")
RECUR_KEYS = ("rrule", "rdate", "exdate")


# ── small helpers ────────────────────────────────────────────────────────────

def when_key(v) -> str:
    """date -> 'd:2026-11-20', aware datetime -> 't:<UTC iso>Z', naive -> 'f:<iso>'."""
    if isinstance(v, datetime):
        if v.tzinfo is None:
            return "f:" + v.replace(microsecond=0).isoformat()
        return "t:" + v.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    return "d:" + v.isoformat()


def _end_key(start, end) -> str:
    if end is None or end == start:
        if isinstance(start, datetime):
            return when_key(start)
        return when_key(start + timedelta(days=1))
    return when_key(end)


def _tz(name: Any) -> str:
    n = str(name or "").strip()
    return "" if n.upper() in ("UTC", "ETC/UTC", "Z", "GMT") else n


def _norm_text(s: Any) -> str:
    return str(s or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _title(s: Any) -> str:
    t = _norm_text(s)
    return "" if t == "(no title)" else t


def norm_rrule(value: str) -> str:
    """`FREQ=WEEKLY;BYDAY=FR` in a fixed order, through the same parser both sides use."""
    try:
        text = vRecur.from_ical(value.strip()).to_ical().decode()
    except Exception:
        text = value.strip()
    return ";".join(sorted(p.strip().upper() for p in text.split(";") if p.strip()))


def digest(canon: Any) -> str:
    return hashlib.sha256(json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def flatten(canon: Dict[str, Any]) -> Dict[str, Any]:
    """Top-level fields plus one entry per exception (`ex/<recurrence-id>`)."""
    flat = {k: v for k, v in canon.items() if k != "ex"}
    for rid, ev in (canon.get("ex") or {}).items():
        flat["ex/" + rid] = ev
    return flat


def unflatten(flat: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in flat.items() if not k.startswith("ex/")}
    out["ex"] = {k[3:]: v for k, v in flat.items() if k.startswith("ex/")}
    return out


def changed_keys(a: Dict[str, Any], b: Dict[str, Any]) -> Set[str]:
    fa, fb = flatten(a or {}), flatten(b or {})
    return {k for k in set(fa) | set(fb) if fa.get(k, SENTINEL) != fb.get(k, SENTINEL)}


def merge3(base: Dict[str, Any], g: Dict[str, Any], n: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Field-level three-way merge. None when both sides changed the SAME field differently."""
    fb, fg, fn = flatten(base or {}), flatten(g), flatten(n)
    dg, dn = changed_keys(base or {}, g), changed_keys(base or {}, n)
    for k in dg & dn:
        if fg.get(k, SENTINEL) != fn.get(k, SENTINEL):
            return None
    out = dict(fb)
    for k in dg | dn:
        src = fg if k in dg else fn
        if k in src:
            out[k] = src[k]
        else:
            out.pop(k, None)
    return unflatten(out)


# ── Google side ──────────────────────────────────────────────────────────────

def _reminders_google(ev: Dict[str, Any]) -> List[int]:
    r = ev.get("reminders") or {}
    if r.get("useDefault"):
        return []
    out = []
    for o in (r.get("overrides") or [])[:5]:
        try:
            out.append(int(o.get("minutes")))
        except (TypeError, ValueError):
            continue
    return sorted(set(out))


def _fields_google(ev: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    start, end = gics._when(ev.get("start")), gics._when(ev.get("end"))
    if start is None:
        return None
    return {"summary": _title(ev.get("summary")), "description": _norm_text(gics._plain(str(ev.get("description") or ""))),
            "location": _norm_text(ev.get("location")), "start": when_key(start), "end": _end_key(start, end),
            "tz": _tz((ev.get("start") or {}).get("timeZone")) if isinstance(start, datetime) else "",
            "status": "tentative" if ev.get("status") == "tentative" else "confirmed",
            "transp": "transparent" if ev.get("transparency") == "transparent" else "opaque",
            "visibility": "private" if ev.get("visibility") in ("private", "confidential") else "default",
            "reminders": _reminders_google(ev)}


def _recur_google(lines: Iterable[str]) -> Dict[str, List[str]]:
    keep = [ln for ln in lines if ln.split(":", 1)[0].split(";", 1)[0].upper() in RECUR_KEYS_UP]
    out: Dict[str, List[str]] = {"rrule": [], "rdate": [], "exdate": []}
    if not keep:
        return out
    for ln in keep:                                  # one line at a time: a bad line costs only itself
        try:
            comp = Event.from_ical("BEGIN:VEVENT\r\n" + ln + "\r\nEND:VEVENT\r\n")
        except Exception:
            continue
        _recur_from_component(comp, out)
    for k in out:
        out[k] = sorted(set(out[k]))
    return out


RECUR_KEYS_UP = ("RRULE", "EXDATE", "RDATE")


def _props(comp, name: str) -> list:
    p = comp.get(name)
    return [] if p is None else (p if isinstance(p, list) else [p])


def _recur_from_component(comp, out: Dict[str, List[str]]) -> None:
    for p in _props(comp, "rrule"):
        out["rrule"].append(norm_rrule(p.to_ical().decode()))
    for name, key in (("exdate", "exdate"), ("rdate", "rdate")):
        for p in _props(comp, name):
            for d in getattr(p, "dts", []):
                v = d.dt
                if isinstance(v, tuple):                  # an RDATE period: not supported, ignore
                    continue
                out[key].append(when_key(v))


def google_series(events: List[Dict[str, Any]]) -> Optional[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """(canonical, extra) of ONE Google series, or None when nothing live is left."""
    master = next((x for x in events if x.get("recurrence") and not x.get("recurringEventId")), None)
    if master is not None:
        if master.get("status") == "cancelled":
            return None
        top = _fields_google(master)
        if top is None:
            return None
        rec = _recur_google(master.get("recurrence") or [])
        ex: Dict[str, Any] = {}
        exdate = set(rec["exdate"])
        for ev in events:
            if ev is master or not ev.get("recurringEventId"):
                continue
            orig = gics._when(ev.get("originalStartTime"))
            if orig is None:
                continue
            if ev.get("status") == "cancelled":
                exdate.add(when_key(orig))
            else:
                f = _fields_google(ev)
                if f is not None:
                    ex[when_key(orig)] = f
        canon = dict(top, rrule=rec["rrule"], rdate=rec["rdate"], exdate=sorted(exdate), ex=ex)
        return canon, extra_google(master)
    live = [e for e in events if e.get("status") != "cancelled"]
    if not live:
        return None
    if len(live) == 1 and not live[0].get("recurringEventId"):
        top = _fields_google(live[0])
        if top is None:
            return None
        return dict(top, rrule=[], rdate=[], exdate=[], ex={}), extra_google(live[0])
    return {"orphan": True, "n": len(live)}, {}                # exceptions whose master we cannot see


def extra_google(ev: Dict[str, Any]) -> Dict[str, Any]:
    """What flows Google -> Nextcloud as text only."""
    org = ev.get("organizer") or {}
    att = sorted(((a.get("displayName") or "") + "|" + (a.get("email") or "")) for a in ev.get("attendees") or []
                 if not a.get("resource"))
    return {"organizer": "" if org.get("self") else str(org.get("displayName") or org.get("email") or ""),
            "attendees": att[:50], "meet": str(ev.get("hangoutLink") or ""), "link": str(ev.get("htmlLink") or "")}


def google_rights(events: List[Dict[str, Any]], role: str) -> Tuple[bool, bool]:
    """(may edit, may delete) for the person on this series, from what Google reports."""
    if role not in EDITABLE_ROLES:
        return False, False
    master = next((x for x in events if not x.get("recurringEventId")), None) or (events[0] if events else None)
    if master is None:
        return False, False
    if (master.get("eventType") or "default") != "default" or master.get("locked"):
        return False, False
    org, cre = master.get("organizer") or {}, master.get("creator") or {}
    owned = bool(org.get("self")) or (not org and bool(cre.get("self")))
    priv = (master.get("extendedProperties") or {}).get("private") or {}
    owned = owned or priv.get("eri_origin") == "nc"
    return owned or bool(master.get("guestsCanModify")), owned


# ── Nextcloud side ───────────────────────────────────────────────────────────

def _cut_footer(desc: str) -> str:
    i = desc.find(gics.FOOTER_MARK)
    return desc if i < 0 else desc[:i]


def _fields_nc(comp) -> Optional[Dict[str, Any]]:
    if comp.get("dtstart") is None:
        return None
    start = comp.decoded("dtstart")
    if isinstance(start, datetime) and start.tzinfo is None:
        pass                                              # floating: kept as such
    end = None
    if comp.get("dtend") is not None:
        end = comp.decoded("dtend")
    elif comp.get("duration") is not None:
        end = start + comp.decoded("duration")
    tzname = ""
    if isinstance(start, datetime):
        tzname = _tz(comp["dtstart"].params.get("TZID", ""))
    alarms = []
    for sub in comp.subcomponents:
        if sub.name != "VALARM" or sub.get("trigger") is None:
            continue
        trig = sub.decoded("trigger")
        if isinstance(trig, timedelta) and trig <= timedelta(0) and \
                str(sub["trigger"].params.get("RELATED", "START")).upper() == "START":
            alarms.append(int(-trig.total_seconds() // 60))
    status = str(comp.get("status") or "").upper()
    cls = str(comp.get("class") or "").upper()
    return {"summary": _title(comp.get("summary")), "description": _norm_text(_cut_footer(str(comp.get("description") or ""))),
            "location": _norm_text(comp.get("location")), "start": when_key(start), "end": _end_key(start, end),
            "tz": tzname, "status": "tentative" if status == "TENTATIVE" else "confirmed",
            "transp": "transparent" if str(comp.get("transp") or "").upper() == "TRANSPARENT" else "opaque",
            "visibility": "private" if cls in ("PRIVATE", "CONFIDENTIAL") else "default",
            "reminders": sorted(set(alarms))[:5]}


def nc_series(ics: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(uid, canonical) of the iCalendar object, or None when it holds no usable event."""
    try:
        cal = Calendar.from_ical(ics)
    except Exception:
        return None
    vevs = [c for c in cal.walk("VEVENT")]
    if not vevs:
        return None
    uid = str(vevs[0].get("uid") or "")
    vevs = [v for v in vevs if str(v.get("uid") or "") == uid]
    master = next((v for v in vevs if v.get("recurrence-id") is None), None)
    if master is None:
        return uid, {"orphan": True, "n": len(vevs)}
    top = _fields_nc(master)
    if top is None:
        return uid, {"orphan": True, "n": len(vevs)}
    rec: Dict[str, List[str]] = {"rrule": [], "rdate": [], "exdate": []}
    _recur_from_component(master, rec)
    ex: Dict[str, Any] = {}
    for v in vevs:
        if v is master:
            continue
        f = _fields_nc(v)
        if f is not None:
            ex[when_key(v.decoded("recurrence-id"))] = f
    for k in rec:
        rec[k] = sorted(set(rec[k]))
    return uid, dict(top, rrule=rec["rrule"], rdate=rec["rdate"], exdate=rec["exdate"], ex=ex)


# ── canonical -> Google ──────────────────────────────────────────────────────

def _dt_google(key: str, tz: str, cal_tz: str) -> Dict[str, str]:
    kind, _, val = key.partition(":")
    if kind == "d":
        return {"date": val}
    if kind == "f":
        return {"dateTime": val, "timeZone": tz or cal_tz or "UTC"}
    dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
    zone = tz or cal_tz or "UTC"
    try:
        dt = dt.astimezone(ZoneInfo(zone))
    except Exception:
        zone = "UTC"
    return {"dateTime": dt.isoformat(), "timeZone": zone}


def _recurrence_lines(c: Dict[str, Any]) -> List[str]:
    lines = ["RRULE:" + r for r in c.get("rrule") or []]
    lines += ["RDATE:" + _ical_when(v) if not v.startswith("d:") else "RDATE;VALUE=DATE:" + _ical_when(v)
              for v in c.get("rdate") or []]
    lines += ["EXDATE;VALUE=DATE:" + _ical_when(v) if v.startswith("d:") else "EXDATE:" + _ical_when(v)
              for v in c.get("exdate") or []]
    return lines


def _ical_when(key: str) -> str:
    kind, _, val = key.partition(":")
    if kind == "d":
        return val.replace("-", "")
    return val.replace("-", "").replace(":", "")


def to_google(c: Dict[str, Any], keys: Optional[Set[str]], cal_tz: str) -> Dict[str, Any]:
    """Google event fields for the canonical event `c`; only those whose canonical key is in
    `keys` (None = all). Used both for a PATCH and, with None, for a new event."""
    def want(*ks):
        return keys is None or any(k in keys for k in ks)
    out: Dict[str, Any] = {}
    if want("summary"):
        out["summary"] = c.get("summary", "")
    if want("description"):
        out["description"] = c.get("description", "")
    if want("location"):
        out["location"] = c.get("location", "")
    if want("start", "end", "tz"):
        out["start"] = _dt_google(c["start"], c.get("tz", ""), cal_tz)
        out["end"] = _dt_google(c["end"], c.get("tz", ""), cal_tz)
    if want("status"):
        out["status"] = c.get("status", "confirmed")
    if want("transp"):
        out["transparency"] = c.get("transp", "opaque")
    if want("visibility"):
        out["visibility"] = c.get("visibility", "default")
    if want("reminders"):
        r = c.get("reminders") or []
        out["reminders"] = ({"useDefault": False, "overrides": [{"method": "popup", "minutes": m} for m in r]}
                            if r else {"useDefault": True})
    if (want("rrule", "rdate", "exdate")) and c.get("rrule"):
        out["recurrence"] = _recurrence_lines(c)
    return out


def instance_id(master_id: str, rid: str) -> str:
    """Google's id of one instance of a recurring event: `<master>_<original start>`."""
    kind, _, val = rid.partition(":")
    return f"{master_id}_{_ical_when(rid)}" if kind in ("d", "t") else f"{master_id}_{val}"


def new_google_id(nc_uid: str) -> str:
    """Deterministic and valid (base32hex alphabet, 5..1024 chars): creating the same Nextcloud
    event twice cannot make two Google events (the second insert answers 409)."""
    import base64
    return "eri" + base64.b32hexencode(hashlib.sha1(nc_uid.encode()).digest()).decode().lower().rstrip("=")
