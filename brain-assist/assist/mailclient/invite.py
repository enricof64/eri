# SPDX-License-Identifier: MPL-2.0
"""A calendar invitation (iCalendar, RFC 5545 / iTIP RFC 5546) as the reader shows it: ERI Mail M9, slice 1a.

Pure and offline. It reads one `text/calendar` part into a small, bounded, display-only dict. It never fetches a URL, never
follows an attachment inside the event, never keeps the free text (`DESCRIPTION` is dropped) and never answers anything: an
answer is a separate action a person approves (slice 1b). Time zones come from the IANA database only; a zone name this
machine does not know (a vendor's own name) is kept as written and the time is left unconverted, flagged `tz_unknown`.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

MAX_BYTES = 262_144
MAX_LINES = 4000
MAX_ATTENDEES = 50
METHODS = {"REQUEST", "PUBLISH", "CANCEL", "REPLY", "COUNTER", "DECLINECOUNTER", "REFRESH", "ADD"}
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_ESC = re.compile(r"\\([nN,;\\])")


def _text(v: str, cap: int) -> str:
    v = _ESC.sub(lambda m: " " if m.group(1) in "nN" else m.group(1), v)
    return _CTRL.sub("", v).strip()[:cap]


def _unfold(data: bytes) -> List[str]:
    out: List[str] = []
    for ln in data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if ln[:1] in (" ", "\t") and out:
            out[-1] += ln[1:]
        else:
            out.append(ln)
        if len(out) > MAX_LINES:
            break
    return out


def _line(ln: str) -> Optional[Tuple[str, Dict[str, str], str]]:
    """`NAME;P=v;P2="v:2":value` -> (NAME, {P: v}, value). A quoted parameter may hold `:` and `;`."""
    i, quoted = 0, False
    while i < len(ln):
        c = ln[i]
        if c == '"':
            quoted = not quoted
        elif c == ":" and not quoted:
            break
        i += 1
    else:
        return None
    head, value = ln[:i], ln[i + 1:]
    parts: List[str] = []
    cur, quoted = "", False
    for c in head:
        if c == '"':
            quoted = not quoted
        if c == ";" and not quoted:
            parts.append(cur)
            cur = ""
        else:
            cur += c
    parts.append(cur)
    params = {}
    for p in parts[1:]:
        k, _, v = p.partition("=")
        params[k.upper()] = v.strip('"')
    return parts[0].upper(), params, value


def _when(value: str, params: Dict[str, str]) -> Tuple[Optional[str], bool, str, bool]:
    """(iso, all_day, tz, tz_unknown). A UTC time keeps its `Z`; a known zone gets its offset; a date is a day."""
    v = value.strip()
    if params.get("VALUE", "").upper() == "DATE" or re.fullmatch(r"\d{8}", v):
        try:
            return date(int(v[:4]), int(v[4:6]), int(v[6:8])).isoformat(), True, "", False
        except ValueError:
            return None, False, "", False
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})(Z?)", v)
    if not m:
        return None, False, "", False
    try:
        dt = datetime(*(int(x) for x in m.groups()[:6]))
    except ValueError:
        return None, False, "", False
    if m.group(7):
        return dt.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z"), False, "UTC", False
    tzid = _text(params.get("TZID", ""), 64)
    if not tzid:
        return dt.isoformat(), False, "", False                    # floating: the person's own clock, said as such
    try:
        return dt.replace(tzinfo=ZoneInfo(tzid)).isoformat(), False, tzid, False
    except Exception:                                                # unknown name: kept as written, not guessed
        return dt.isoformat(), False, tzid, True


def _who(value: str, params: Dict[str, str]) -> Dict[str, str]:
    addr = re.sub(r"^mailto:", "", value.strip(), flags=re.I).lower()
    return {"name": _text(params.get("CN", ""), 120), "addr": _text(addr, 200)}


def parse(data: bytes, *, mine: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    """The first `VEVENT` of `data` as `{method, uid, sequence, title, start, end, all_day, tz, tz_unknown, place, recurring,
    cancelled, organizer, attendees, me}`, or None when there is no event. `mine`: the person's own addresses (lower case), to
    say what they answered so far."""
    if not data or len(data) > MAX_BYTES:
        return None
    method, ev, depth_tz, in_ev, done = "", {}, 0, False, False
    attendees: List[Dict[str, str]] = []
    for ln in _unfold(data):
        rec = _line(ln)
        if rec is None:
            continue
        name, params, value = rec
        if name == "BEGIN":
            v = value.strip().upper()
            if v == "VTIMEZONE":
                depth_tz += 1
            elif v == "VEVENT" and not depth_tz and not done:
                in_ev = True
            continue
        if name == "END":
            v = value.strip().upper()
            if v == "VTIMEZONE":
                depth_tz = max(0, depth_tz - 1)
            elif v == "VEVENT" and in_ev:
                in_ev, done = False, True
            continue
        if depth_tz:
            continue
        if not in_ev:
            if name == "METHOD" and not method:
                method = value.strip().upper()
            continue
        if name == "ATTENDEE":
            if len(attendees) < MAX_ATTENDEES:
                a = _who(value, params)
                a["partstat"] = params.get("PARTSTAT", "NEEDS-ACTION").upper()[:20]
                a["role"] = params.get("ROLE", "REQ-PARTICIPANT").upper()[:20]
                attendees.append(a)
        elif name in ("DTSTART", "DTEND", "ORGANIZER", "SUMMARY", "LOCATION", "UID", "SEQUENCE", "STATUS", "RRULE") and name not in ev:
            ev[name] = (value, params)
    if not done or "DTSTART" not in ev:
        return None
    start, all_day, tz, tz_unknown = _when(*ev["DTSTART"])
    if start is None:
        return None
    end = _when(*ev["DTEND"])[0] if "DTEND" in ev else None
    method = method if method in METHODS else ""
    status = ev.get("STATUS", ("", {}))[0].strip().upper()
    seq = ev.get("SEQUENCE", ("0", {}))[0].strip()
    org = _who(*ev["ORGANIZER"]) if "ORGANIZER" in ev else None
    own = {a.lower() for a in (mine or []) if a}
    me = next((a["partstat"] for a in attendees if a["addr"] in own), None)
    return {
        "method": method, "uid": _text(ev.get("UID", ("", {}))[0], 200), "sequence": int(seq) if seq.isdigit() and len(seq) < 6 else 0,
        "title": _text(ev.get("SUMMARY", ("", {}))[0], 200), "start": start, "end": end, "all_day": all_day, "tz": tz, "tz_unknown": tz_unknown,
        "place": _text(ev.get("LOCATION", ("", {}))[0], 200), "recurring": "RRULE" in ev,
        "cancelled": method == "CANCEL" or status == "CANCELLED", "organizer": org, "attendees": attendees, "me": me,
    }
