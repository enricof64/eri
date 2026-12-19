# SPDX-License-Identifier: MPL-2.0
"""Free slots between busy intervals (pure functions, local time)."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Iterable, List, Optional, Tuple

Interval = Tuple[datetime, datetime]


def parse_hhmm(s: Optional[str], default: time) -> time:
    try:
        h, m = str(s).split(":")
        return time(int(h), int(m))
    except (ValueError, AttributeError):
        return default


def to_local(s: str, tz: Any) -> Optional[datetime]:
    """An ISO date-time in `tz` (naive = already local). None for a date only."""
    s = (s or "").strip()
    if len(s) <= 10:
        return None
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=tz) if d.tzinfo is None else d.astimezone(tz)


def busy_of(events: Iterable[dict], tz: Any, *, honor_transparent: bool = False, all_day_blocks: bool = False) -> List[Interval]:
    """Busy intervals of timed events; all-day events do not block a slot
    (holidays, birthdays, «working from home»).

    `honor_transparent` (default False = the historical behaviour of `calendar_free`): skip events shown as «Free»
    (TRANSP:TRANSPARENT). `all_day_blocks` (default False): an all-day event blocks its whole local day(s) (end exclusive).
    The booking engine (`agenda/availability.py`) always does both; `calendar_free` keeps its historical behaviour."""
    out = []
    for ev in events:
        if honor_transparent and ev.get("transparent"):
            continue
        if ev.get("all_day"):
            if all_day_blocks:
                try:
                    d0 = date.fromisoformat(str(ev.get("start") or "")[:10])
                    d1 = date.fromisoformat(str(ev.get("end") or "")[:10]) if ev.get("end") else d0 + timedelta(days=1)
                except ValueError:
                    continue
                if d1 <= d0:
                    d1 = d0 + timedelta(days=1)
                out.append((datetime.combine(d0, time(0, 0), tzinfo=tz), datetime.combine(d1, time(0, 0), tzinfo=tz)))
            continue
        a = to_local(ev.get("start") or "", tz)
        if a is None:
            continue
        b = to_local(ev.get("end") or "", tz) or a + timedelta(hours=1)
        if b > a:
            out.append((a, b))
    return out


def free_slots(day: date, busy: List[Interval], tz: Any, day_start: time, day_end: time,
               min_minutes: int, not_before: Optional[datetime] = None) -> List[Interval]:
    """Gaps of at least `min_minutes` in [day_start, day_end] of `day`."""
    lo = datetime.combine(day, day_start, tzinfo=tz)
    hi = datetime.combine(day, day_end, tzinfo=tz)
    if not_before is not None and not_before > lo:
        # round up to the next quarter of an hour
        q = not_before.replace(second=0, microsecond=0)
        q += timedelta(minutes=(-q.minute) % 15)
        lo = max(lo, q)
    if hi <= lo:
        return []
    cur = lo
    out: List[Interval] = []
    for a, b in sorted((max(a, lo), min(b, hi)) for a, b in busy if b > lo and a < hi):
        if a > cur and (a - cur) >= timedelta(minutes=min_minutes):
            out.append((cur, a))
        cur = max(cur, b)
    if hi > cur and (hi - cur) >= timedelta(minutes=min_minutes):
        out.append((cur, hi))
    return out


def fmt_slot(a: datetime, b: datetime) -> str:
    mins = int((b - a).total_seconds() // 60)
    dur = f"{mins // 60} h {mins % 60:02d}" if mins >= 60 else f"{mins} min"
    return f"{a:%H:%M}–{b:%H:%M} ({dur})"
