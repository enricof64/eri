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


# ── the answer (M9 slice 1b) ────────────────────────────────────────────────

RESPONSES = {"accept": ("ACCEPTED", "Accepted"), "decline": ("DECLINED", "Declined"), "tentative": ("TENTATIVE", "Tentative")}


class ReplyRefused(ValueError):
    """Why an invitation cannot be answered from here. `code` is stable (`mail.invite_*`), `str(e)` is plain."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _esc(v: str) -> str:
    return _CTRL.sub("", v).replace("\\", "\\\\").replace(";", "\;").replace(",", "\\,").replace("\n", "\\n")[:200]


def _param(v: str) -> str:
    return _CTRL.sub("", v).replace('"', "'").replace(":", " ").replace(";", " ").replace(",", " ")[:120].strip()


def _fold(line: str) -> str:
    out, b = [], line.encode("utf-8")
    while len(b) > 74:
        cut = 74
        while cut > 0 and (b[cut] & 0xC0) == 0x80:
            cut -= 1
        out.append(b[:cut].decode("utf-8"))
        b = b[cut:]
        b = b" " + b
    out.append(b.decode("utf-8"))
    return "\r\n".join(out)


def reply(data: bytes, response: str, mine: List[str], *, now: Optional[datetime] = None,
          senders: Optional[List[str]] = None, organizer_confirmed: bool = False) -> Dict[str, Any]:
    """The answer to one invitation as `{ical, to, subject, body, uid, title}`, or `ReplyRefused`. Only what iTIP (RFC 5546) asks of a
    REPLY goes out: the event's UID, SEQUENCE, start/end as the organiser wrote them, the title, the organiser, and ONE attendee, the
    person's own address, with the answer. The free text, the other attendees and any link of the original never leave. An invitation
    that is not a plain REQUEST, is cancelled, is one occurrence of a series (RECURRENCE-ID), names no organiser, or does not list
    the person among its attendees (a forward, a Bcc) is refused: answering it would say something the person did not mean."""
    if response not in RESPONSES:
        raise ReplyRefused("mail.invite_bad_response", "answer with accept, decline or tentative")
    inv = parse(data, mine=mine)
    if inv is None:
        raise ReplyRefused("mail.invite_none", "this message has no usable invitation")
    if inv["method"] != "REQUEST":
        raise ReplyRefused("mail.invite_not_request", "only an invitation that asks for an answer can be answered")
    if inv["cancelled"]:
        raise ReplyRefused("mail.invite_cancelled", "this event was cancelled")
    org = inv["organizer"]
    if not org or not re.fullmatch(r"[^\s@<>\",;:]{1,64}@[^\s@<>\",;:]{1,190}", org["addr"] or ""):
        raise ReplyRefused("mail.invite_no_organizer", "the invitation names no one to answer to")
    if senders is not None and not organizer_confirmed and org["addr"].lower() not in {a.lower() for a in senders if a}:
        # the calendar part names an organiser who did not send this message: the answer would go to a third party the
        # message merely mentions (confirms a live address, reflects mail). The person may still confirm it.
        raise ReplyRefused("mail.invite_organizer_differs", f"the organiser ({org['addr']}) is not who sent this message: confirm to answer them")
    own = {a.lower() for a in mine if a}
    me = next((a for a in inv["attendees"] if a["addr"] in own), None)
    if me is None:
        raise ReplyRefused("mail.invite_not_invited", "this mailbox is not on the list of guests: it may have been forwarded to you")
    raw: Dict[str, Tuple[str, Dict[str, str]]] = {}
    in_ev, tz = False, 0
    for ln in _unfold(data):
        rec = _line(ln)
        if rec is None:
            continue
        name, params, value = rec
        v = value.strip().upper()
        if name == "BEGIN":
            tz += v == "VTIMEZONE"
            in_ev = in_ev or (v == "VEVENT" and not tz)
        elif name == "END":
            tz -= v == "VTIMEZONE" and tz > 0
            if v == "VEVENT" and in_ev:
                break
        elif in_ev and not tz and name in ("DTSTART", "DTEND", "RECURRENCE-ID") and name not in raw:
            raw[name] = (value, params)
    if "RECURRENCE-ID" in raw:
        raise ReplyRefused("mail.invite_occurrence", "this answer would apply to one occurrence of a series: answer it in your calendar")
    when = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    def stamp(k: str) -> str:
        value, params = raw[k]
        if not re.fullmatch(r"\d{8}(T\d{6}Z?)?", value.strip()):
            raise ReplyRefused("mail.invite_none", "this message has no usable invitation")
        ps = "".join(f";{p}={_param(params[p])}" for p in ("VALUE", "TZID") if params.get(p))
        return f"{k}{ps}:{value.strip()}"
    partstat, word = RESPONSES[response]
    lines = ["BEGIN:VCALENDAR", "PRODID:-//ERI Mail//EN", "VERSION:2.0", "CALSCALE:GREGORIAN", "METHOD:REPLY", "BEGIN:VEVENT",
             f"UID:{_esc(inv['uid'])}", f"SEQUENCE:{inv['sequence']}", f"DTSTAMP:{when}"]
    lines += [stamp(k) for k in ("DTSTART", "DTEND") if k in raw]
    cn = f";CN={_param(org['name'])}" if org["name"] and _param(org["name"]) else ""
    mn = f";CN={_param(me['name'])}" if me["name"] and _param(me["name"]) else ""
    lines += [f"SUMMARY:{_esc(inv['title'])}", f"ORGANIZER{cn}:mailto:{org['addr']}", f"ATTENDEE{mn};PARTSTAT={partstat}:mailto:{me['addr']}",
              "END:VEVENT", "END:VCALENDAR"]
    title = inv["title"] or "event"
    return {"ical": "\r\n".join(_fold(x) for x in lines) + "\r\n", "to": org["addr"], "uid": inv["uid"], "title": title, "partstat": partstat,
            "subject": f"{word}: {title}"[:200], "body": f"{word.lower()}: {title}\n"}
