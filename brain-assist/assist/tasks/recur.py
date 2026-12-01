# SPDX-License-Identifier: AGPL-3.0-only
"""Next occurrence of a recurring task: completing it moves the due date
forward (what Tasks.org, Apple Reminders and Nextcloud Tasks do), instead of
storing a completed copy per occurrence.

The subset of RRULE that task apps write: FREQ=DAILY|WEEKLY|MONTHLY|YEARLY,
INTERVAL, BYDAY (weekly: list of days; monthly: one `1MO`/`-1FR`), BYMONTHDAY
(one day), COUNT and UNTIL (end of the series). Anything else: the rule is
kept as it is and the plain FREQ/INTERVAL step is used. The Android app has
the twin of this file (`Recurrence.kt`); tests pin both on the same cases.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Dict, Optional, Union

When = Union[date, datetime]
_DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def parse_rrule(rule: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for part in (rule or "").upper().removeprefix("RRULE:").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _add_months(d: date, months: int, day: Optional[int] = None) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    last = calendar.monthrange(y, m)[1]
    return date(y, m, min(day or d.day, last))


def _nth_weekday(y: int, m: int, n: int, wd: int) -> Optional[date]:
    days = [date(y, m, d) for d in range(1, calendar.monthrange(y, m)[1] + 1)
            if date(y, m, d).weekday() == wd]
    try:
        return days[n - 1] if n > 0 else days[n]
    except IndexError:
        return None


def _next_day(d: date, r: Dict[str, str]) -> date:
    freq = r.get("FREQ", "DAILY")
    try:
        n = max(1, int(r.get("INTERVAL", "1")))
    except ValueError:
        n = 1
    byday = [x for x in r.get("BYDAY", "").split(",") if x]
    if freq == "DAILY":
        return d + timedelta(days=n)
    if freq == "WEEKLY":
        wds = sorted({_DAYS.index(x[-2:]) for x in byday if x[-2:] in _DAYS})
        if not wds:
            return d + timedelta(weeks=n)
        later = [w for w in wds if w > d.weekday()]
        if later:
            return d + timedelta(days=later[0] - d.weekday())
        # first chosen day of the week `n` weeks on
        start = d - timedelta(days=d.weekday()) + timedelta(weeks=n)
        return start + timedelta(days=wds[0])
    if freq == "MONTHLY":
        if byday and len(byday) == 1 and byday[0][-2:] in _DAYS:
            spec = byday[0]
            try:
                nth = int(spec[:-2] or "1")
            except ValueError:
                nth = 1
            wd = _DAYS.index(spec[-2:])
            for k in range(1, 25):
                c = _add_months(d.replace(day=1), n * k)
                hit = _nth_weekday(c.year, c.month, nth, wd)
                if hit:
                    return hit
            return _add_months(d, n)
        mday = r.get("BYMONTHDAY", "")
        day = int(mday) if mday.lstrip("-").isdigit() and "," not in mday else None
        if day is not None and day < 0:
            c = _add_months(d.replace(day=1), n)
            return date(c.year, c.month, calendar.monthrange(c.year, c.month)[1] + day + 1)
        return _add_months(d, n, day)
    if freq == "YEARLY":
        return _add_months(d, 12 * n)
    return d + timedelta(days=n)


def _until(r: Dict[str, str]) -> Optional[date]:
    u = r.get("UNTIL", "")
    try:
        return date(int(u[0:4]), int(u[4:6]), int(u[6:8])) if len(u) >= 8 else None
    except ValueError:
        return None


def next_due(due: When, rule: str, *, after: Optional[date] = None) -> Optional[When]:
    """The occurrence after `due` (and after `after`, so an overdue daily task
    completed today lands on tomorrow, not on yesterday+1). None = series over
    (UNTIL passed or COUNT=1; COUNT is decremented by `advance_rule`)."""
    r = parse_rrule(rule)
    if not r.get("FREQ"):
        return None
    if r.get("COUNT", "").isdigit() and int(r["COUNT"]) <= 1:
        return None
    is_dt = isinstance(due, datetime)
    d = due.date() if is_dt else due
    nxt = _next_day(d, r)
    guard = 0
    while after is not None and nxt <= after and guard < 1000:
        nxt = _next_day(nxt, r)
        guard += 1
    until = _until(r)
    if until and nxt > until:
        return None
    if is_dt:
        return due.replace(year=nxt.year, month=nxt.month, day=nxt.day)
    return nxt


def advance_rule(rule: str) -> str:
    """The rule for the remaining series (COUNT minus one), else unchanged."""
    r = parse_rrule(rule)
    if r.get("COUNT", "").isdigit():
        r["COUNT"] = str(max(1, int(r["COUNT"]) - 1))
        order = ["FREQ"] + [k for k in r if k != "FREQ"]
        return ";".join(f"{k}={r[k]}" for k in order)
    return rule
