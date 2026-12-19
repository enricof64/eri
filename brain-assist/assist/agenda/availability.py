# SPDX-License-Identifier: MPL-2.0
"""Bookable start times: weekly hours + overrides - busy time, with buffers, notice and horizon (pure, no I/O).

This is NOT `slots.py`. `slots.free_slots` answers «when am I free for a task today» in the server's local time and
deliberately ignores all-day events. A booking page answers «which instants may a stranger pick», across time zones
and DST, and must never offer a moment the owner is away. So here:

- everything is computed on REAL instants (aware UTC datetimes); a local concept (the weekly window «09:00-12:00») is
  turned into instants with the schedule's IANA zone exactly once;
- a wall time that does not exist (spring forward) maps to the first real instant after the gap, an ambiguous one
  (fall back) to its first occurrence (`fold=0`): a window across the change simply has more or fewer real minutes;
- the busy set honours `transparent` («show as free»), blocks the whole local day for an opaque all-day event, reads a
  floating (zone-less) event as owner wall time, and can be narrowed to the calendars the owner ticked, identified by
  `(owner, name)` and never by name alone.

The caller (the booking service) is responsible for failing closed when the calendar read failed: this module only
turns inputs into starts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from zoneinfo import ZoneInfo

UTC = timezone.utc
Interval = Tuple[datetime, datetime]
Window = Tuple[time, time]
CalendarKey = Tuple[str, str]               # (owner, calendar name)

MAX_RANGE_DAYS = 62
MAX_HORIZON_DAYS = 366


def zone(name: str) -> ZoneInfo:
    """`ZoneInfo(name)`; ValueError (not a mix of KeyError/OSError) for anything that is not an IANA zone."""
    try:
        if not name or "/" not in name and name.upper() != "UTC":
            raise ValueError
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001 - ZoneInfoNotFoundError, KeyError, ValueError, OSError on a malformed key
        raise ValueError(f"unknown time zone: {str(name)[:60]!r}") from None


@dataclass(frozen=True)
class Rules:
    """What a bookable thing allows. Times are the OWNER's local ones; `tz` is the owner's IANA zone."""
    tz: str
    weekly: Dict[int, Sequence[Window]]                 # 0 = Monday ... 6 = Sunday
    duration_min: int = 30
    step_min: int = 30                                  # distance between two offered starts
    buffer_before_min: int = 0
    buffer_after_min: int = 0
    min_notice_min: int = 0
    horizon_days: int = 60
    max_per_day: Optional[int] = None
    replace: Dict[date, Sequence[Window]] = field(default_factory=dict)   # a day's hours replaced (empty = day off)
    extra: Dict[date, Sequence[Window]] = field(default_factory=dict)     # hours ADDED to a day («free Thursday 3-4pm»)

    def check(self) -> "Rules":
        zone(self.tz)
        if not 5 <= self.duration_min <= 24 * 60:
            raise ValueError("duration_min: 5..1440")
        if not 5 <= self.step_min <= 24 * 60:
            raise ValueError("step_min: 5..1440")
        for n in (self.buffer_before_min, self.buffer_after_min):
            if not 0 <= n <= 24 * 60:
                raise ValueError("buffer: 0..1440")
        if not 0 <= self.min_notice_min <= 366 * 24 * 60:
            raise ValueError("min_notice_min out of range")
        if not 1 <= self.horizon_days <= MAX_HORIZON_DAYS:
            raise ValueError(f"horizon_days: 1..{MAX_HORIZON_DAYS}")
        if self.max_per_day is not None and self.max_per_day < 1:
            raise ValueError("max_per_day: at least 1 (or none)")
        return self


# ── the busy set ────────────────────────────────────────────────────────────

def _parse(s: str) -> Optional[datetime]:
    s = (s or "").strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _day_of(s: str) -> Optional[date]:
    try:
        return date.fromisoformat((s or "").strip()[:10])
    except ValueError:
        return None


def _local_midnight(d: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(d, time(0, 0), tzinfo=tz).astimezone(UTC)


def busy_intervals(events: Iterable[dict], tz: str, *, calendars: Optional[Set[CalendarKey]] = None,
                   ignore: Optional[Set[CalendarKey]] = None) -> List[Interval]:
    """UTC intervals during which the owner is NOT bookable, from the events eri-brain-api normalizes.

    - `transparent` («Free») events never block.
    - A timed event blocks [start, end); without an end, one hour. A floating one (no offset) is read in `tz`.
    - An opaque ALL-DAY event blocks every whole local day it covers (`end` is exclusive, as in CalDAV).
    - `calendars`: only events of these `(owner, name)` calendars count (None = every calendar). `ignore`: never count
      these (a subscribed holiday or birthday feed, say). An event with no `owner`/`calendar` is kept only when no
      narrowing was asked for.
    """
    z = zone(tz)
    out: List[Interval] = []
    for ev in events:
        if ev.get("transparent"):
            continue
        key = (str(ev.get("owner") or "").lower(), str(ev.get("calendar") or ""))
        if ignore and key in ignore:
            continue
        if calendars is not None and key not in calendars:
            continue
        if ev.get("all_day"):
            d0 = _day_of(ev.get("start") or "")
            if d0 is None:
                continue
            d1 = _day_of(ev.get("end") or "") or d0 + timedelta(days=1)
            if d1 <= d0:
                d1 = d0 + timedelta(days=1)
            out.append((_local_midnight(d0, z), _local_midnight(d1, z)))
            continue
        a = _parse(ev.get("start") or "")
        if a is None:
            continue
        a = a.replace(tzinfo=z) if a.tzinfo is None else a
        b = _parse(ev.get("end") or "")
        b = (b.replace(tzinfo=z) if b is not None and b.tzinfo is None else b) or a + timedelta(hours=1)
        if b > a:
            out.append((a.astimezone(UTC), b.astimezone(UTC)))
    return out


def merge(intervals: Iterable[Interval]) -> List[Interval]:
    out: List[Interval] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


# ── starts ──────────────────────────────────────────────────────────────────

def _instant(d: date, t: time, z: ZoneInfo) -> datetime:
    return datetime.combine(d, t, tzinfo=z).astimezone(UTC)        # fold=0: first occurrence / first real instant


def windows_of(rules: Rules, d: date) -> List[Interval]:
    """The owner's hours of the LOCAL day `d` as UTC intervals, sorted and merged."""
    z = zone(rules.tz)
    wins = list(rules.replace[d]) if d in rules.replace else list(rules.weekly.get(d.weekday(), ()))
    wins += list(rules.extra.get(d, ()))
    out = []
    for a, b in wins:
        ia = _instant(d, a, z)
        ib = _instant(d + timedelta(days=1), time(0, 0), z) if b == time(0, 0) else _instant(d, b, z)
        if ib > ia:
            out.append((ia, ib))
    return merge(out)


def local_day(t: datetime, tz: str) -> date:
    return t.astimezone(zone(tz)).date()


def available_starts(rules: Rules, busy: Iterable[Interval], now: datetime, first: date, last: date, *,
                     per_day: Optional[Dict[date, int]] = None) -> List[datetime]:
    """Sorted UTC start times bookable on the LOCAL days `first`..`last` inclusive (owner zone).

    `busy`: UTC intervals (events and the owner's own pending/confirmed bookings, WITHOUT buffers: the type's buffers
    are applied here). `per_day`: bookings already held per local day, for `max_per_day`. The grid is anchored at the
    start of each window and walks real elapsed time, so a window across a DST change keeps its real length.
    """
    rules.check()
    if now.tzinfo is None:
        raise ValueError("now must be aware")
    if last < first or (last - first).days > MAX_RANGE_DAYS:
        raise ValueError(f"range: 1..{MAX_RANGE_DAYS + 1} days")
    now = now.astimezone(UTC)
    earliest = now + timedelta(minutes=rules.min_notice_min)
    latest = now + timedelta(days=rules.horizon_days)
    dur = timedelta(minutes=rules.duration_min)
    step = timedelta(minutes=rules.step_min)
    before = timedelta(minutes=rules.buffer_before_min)
    after = timedelta(minutes=rules.buffer_after_min)
    blocks = merge(busy)
    held = per_day or {}
    out: Set[datetime] = set()
    d = first
    while d <= last:
        if rules.max_per_day is None or held.get(d, 0) < rules.max_per_day:
            for wa, wb in windows_of(rules, d):
                s = wa
                while s + dur <= wb:
                    if earliest <= s <= latest and _free(blocks, s - before, s + dur + after):
                        out.add(s)
                    s += step
        d += timedelta(days=1)
    return sorted(out)


def _free(blocks: List[Interval], a: datetime, b: datetime) -> bool:
    """No block overlaps [a, b). `blocks` is sorted and merged."""
    import bisect
    i = bisect.bisect_right(blocks, (a, datetime.max.replace(tzinfo=UTC)))
    if i and blocks[i - 1][1] > a:
        return False
    return not (i < len(blocks) and blocks[i][0] < b)


def is_offered(rules: Rules, busy: Iterable[Interval], now: datetime, start: datetime, *,
               per_day: Optional[Dict[date, int]] = None) -> bool:
    """Would `start` be in the list `available_starts` gives? The server re-checks the visitor's choice with this:
    the client's idea of availability is never trusted."""
    if start.tzinfo is None:
        return False
    d = local_day(start, rules.tz)
    return start.astimezone(UTC) in set(available_starts(rules, busy, now, d, d, per_day=per_day))
