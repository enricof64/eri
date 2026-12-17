# SPDX-License-Identifier: MPL-2.0
"""Dates in Italian for the model, with the day of the week COMPUTED.

Why it exists: the tools gave «04/10 17:59» and the model put
a random day of the week on it («giovedì 4 ottobre», and it was Sunday). An
LLM cannot do the calendar in its head: the day of the week must be written
by the code, in the home timezone (`ASSIST_TZ`), so the model just repeats
it.

    quando(dt)      -> "oggi alle 17:59" | "ieri alle 08:10"
                       | "domenica 4 ottobre alle 17:59" (| "... 2025 alle ...")
    giorno(d)       -> "domenica 4 ottobre" (year only if different from the current one)
    quando_iso(s)   -> like quando(), from an ISO 8601 string ("" if unreadable)
"""
from __future__ import annotations

import os
from datetime import date, datetime
from typing import Optional, Union
from zoneinfo import ZoneInfo

from .config import settings

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre"]


def tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings().timezone)
    except Exception:  # noqa: BLE001 — wrong timezone in the environment: better UTC than a crash
        return ZoneInfo(os.getenv("TZ") or "UTC")


def _now(now: Optional[datetime], zone: ZoneInfo) -> datetime:
    return (now or datetime.now(zone)).astimezone(zone)


def giorno(d: Union[date, datetime], now: Optional[datetime] = None,
           year: Optional[bool] = None) -> str:
    """«domenica 4 ottobre»; the year is added if different from `now`'s
    (or always/never with `year=True/False`)."""
    if isinstance(d, datetime):
        d = d.date()
    ref = _now(now, tz()).date()
    s = f"{GIORNI[d.weekday()]} {d.day} {MESI[d.month - 1]}"
    if year or (year is None and d.year != ref.year):
        s += f" {d.year}"
    return s


def quando(dt: datetime, now: Optional[datetime] = None, relative: bool = True) -> str:
    """Readable date and time in the home timezone. `relative`: «oggi»/«ieri»/«domani»
    instead of the date when possible (they are unambiguous)."""
    zone = tz()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    loc = dt.astimezone(zone)
    ref = _now(now, zone)
    hm = loc.strftime("%H:%M")
    if relative:
        delta = (loc.date() - ref.date()).days
        if delta == 0:
            return f"oggi alle {hm}"
        if delta == -1:
            return f"ieri alle {hm}"
        if delta == 1:
            return f"domani alle {hm}"
    return f"{giorno(loc, ref)} alle {hm}"


def quando_iso(iso: Optional[str], now: Optional[datetime] = None, relative: bool = True) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    return quando(dt, now, relative)
