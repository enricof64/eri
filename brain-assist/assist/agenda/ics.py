# SPDX-License-Identifier: MPL-2.0
"""A VEVENT writer: one event as an iCalendar file (RFC 5545), for a download or a mail attachment.

Pure and small on purpose: ERI wrote only VTODO before (`tasks/vtodo.py`); events went through eri-brain-api (python-caldav)
and never needed a file of their own. A booking confirmation does: the visitor's own calendar app imports it.

What it guarantees: CRLF line ends, lines folded at 75 octets, TEXT escaped (`\\`, `;`, `,`, newline), control characters
stripped, a stable UID, a SEQUENCE that a reschedule bumps, times in UTC (or a DATE for an all-day event). It reuses the
folding and escaping of `tasks/ical.py`, so a file written here parses back with the parser the task store already trusts.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from typing import Iterable, Optional, Union

from ..tasks import ical
from ..tasks.ical import Component, Prop

PRODID = "-//ERI//Agenda//EN"
METHODS = ("PUBLISH", "REQUEST", "CANCEL")
STATUSES = ("CONFIRMED", "TENTATIVE", "CANCELLED")
_UID = re.compile(r"^[A-Za-z0-9@._-]{8,200}$")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ADDR = re.compile(r"^[^\s<>\"'\;,@]+@[^\s<>\"'\;,@]+\.[A-Za-z]{2,}$")
Moment = Union[datetime, date]


def _clean(s: str, limit: int) -> str:
    """Printable text only (newlines are kept: `ical.escape` turns them into `\\n`), cut to `limit`."""
    return _CTRL.sub("", str(s or "").replace("\r\n", "\n").replace("\r", "\n"))[:limit]


def _stamp(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _when(c: Component, name: str, v: Moment) -> None:
    if isinstance(v, datetime):
        if v.tzinfo is None:
            raise ValueError(f"{name}: a time without a zone cannot be written as UTC")
        c.props.append(Prop(name, [], _stamp(v)))
    else:
        c.props.append(Prop(name, [("VALUE", "DATE")], v.strftime("%Y%m%d")))


def event_ics(*, uid: str, summary: str, start: Moment, end: Moment, sequence: int = 0, status: str = "CONFIRMED",
              location: str = "", description: str = "", url: str = "", method: str = "PUBLISH",
              organizer: Optional[str] = None, organizer_name: str = "", attendees: Iterable[str] = (),
              now: Optional[datetime] = None) -> str:
    """The `.ics` text of ONE event.

    `start`/`end`: aware datetimes (written in UTC) or dates (all-day; `end` is exclusive, as in CalDAV).
    `method`: PUBLISH for a plain download, REQUEST/CANCEL for a mail that a calendar app treats as an invitation
    (those two want an `organizer`). `url` must be http(s). Raises ValueError on a malformed uid, method or address.
    """
    if not _UID.match(uid or ""):
        raise ValueError("uid: 8-200 characters of A-Z a-z 0-9 @ . _ -")
    method = method.upper()
    if method not in METHODS:
        raise ValueError(f"method: one of {', '.join(METHODS)}")
    status = status.upper()
    if status not in STATUSES:
        raise ValueError(f"status: one of {', '.join(STATUSES)}")
    if method in ("REQUEST", "CANCEL") and not organizer:
        raise ValueError(f"method {method} needs an organizer")
    if isinstance(start, datetime) != isinstance(end, datetime):
        raise ValueError("start and end must both be dates or both be date-times")
    if isinstance(start, datetime) and (start.tzinfo is None or end.tzinfo is None):
        raise ValueError("start/end: a time without a zone cannot be written as UTC")
    if end <= start:
        raise ValueError("end must be after start")

    ev = Component("VEVENT")
    ev.props.append(Prop("UID", [], uid))
    ev.props.append(Prop("DTSTAMP", [], _stamp(now or datetime.now(timezone.utc))))
    ev.props.append(Prop("SEQUENCE", [], str(max(0, int(sequence)))))
    _when(ev, "DTSTART", start)
    _when(ev, "DTEND", end)
    ev.props.append(Prop("SUMMARY", [], ical.escape(_clean(summary, 200))))
    if location:
        ev.props.append(Prop("LOCATION", [], ical.escape(_clean(location, 200))))
    if description:
        ev.props.append(Prop("DESCRIPTION", [], ical.escape(_clean(description, 2000))))
    if url:
        if not re.match(r"^https?://[^\s]+$", url) or _CTRL.search(url):
            raise ValueError("url: http(s) only")
        ev.props.append(Prop("URL", [], url))
    ev.props.append(Prop("STATUS", [], status))
    ev.props.append(Prop("TRANSP", [], "OPAQUE"))
    if organizer:
        if not _ADDR.match(organizer):
            raise ValueError("organizer: not an address")
        cn = [("CN", '"' + _CTRL.sub("", organizer_name).replace('"', "")[:80] + '"')] if organizer_name else []
        ev.props.append(Prop("ORGANIZER", cn, f"mailto:{organizer}"))
    for a in attendees:
        if not _ADDR.match(a or ""):
            raise ValueError("attendee: not an address")
        ev.props.append(Prop("ATTENDEE", [("PARTSTAT", "ACCEPTED" if status == "CONFIRMED" else "NEEDS-ACTION")],
                             f"mailto:{a}"))

    cal = Component("VCALENDAR", [Prop("VERSION", [], "2.0"), Prop("PRODID", [], PRODID),
                                  Prop("CALSCALE", [], "GREGORIAN"), Prop("METHOD", [], method)], [ev])
    return ical.serialize(cal)
