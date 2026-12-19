# SPDX-License-Identifier: MPL-2.0
"""What blocks the owner's time: calendar events (read through eri-brain-api) plus ERI's own bookings and holds.

Fail closed: if the calendar cannot be read, or eri-brain-api answers 200 with `calendar_errors` (it does that when ONE
calendar failed), there are NO slots, never «all free». A double booking is worse than a page that says «try later».

Which calendars count, per booking type: an explicit list of `(owner, name)` pairs, or the default set = every calendar the
person can read EXCEPT subscribed feeds (read-only ICS: holidays, birthdays) and calendars that are plainly holiday or birthday
lists by name, and EXCEPT other agendas' calendars (a shared family agenda) unless the type opts in. A calendar is
identified by `(owner, name)`, never by name alone.
"""
from __future__ import annotations

import asyncio
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from .. import brain
from ..agenda import availability as av
from ..errors import ApiError
from . import store

UTC = timezone.utc
CACHE_TTL_S = 20.0
FRESH_S = 5.0
_NOISE = re.compile(r"holiday|festiv|feriad|ferien|jours?\s*f[eé]ri|birthday|anniversar|compleann|geburtstag|cumplea", re.I)

_cache: Dict[Tuple[str, str, str], Tuple[float, List[dict]]] = {}
_cals: Dict[str, Tuple[float, List[dict]]] = {}
_locks: Dict[str, asyncio.Lock] = {}


class Unavailable(Exception):
    """The calendar could not be read completely: offer nothing."""


def reset() -> None:
    _cache.clear()
    _cals.clear()
    _locks.clear()


def _lock(owner: str) -> asyncio.Lock:
    lk = _locks.get(owner)
    if lk is None:
        lk = _locks[owner] = asyncio.Lock()
    return lk


async def calendars(owner: str) -> List[dict]:
    hit = _cals.get(owner)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    try:
        d = await brain.calendar_calendars(owner)
    except ApiError as e:
        raise Unavailable(f"calendars: {e.code}") from None
    cals = [c for c in (d or {}).get("calendars") or [] if isinstance(c, dict) and c.get("name")]
    _cals[owner] = (time.time(), cals)
    return cals


def default_set(cals: Iterable[dict], person: str, include_shared: bool) -> Set[Tuple[str, str]]:
    """Every calendar of `person` (and, with `include_shared`, of other agendas) except subscribed feeds and READ-ONLY calendars
    that are plainly holiday or birthday lists by name. A calendar the person can write to keeps blocking whatever it is called:
    their own «Holidays» calendar is where they mark time off."""
    out: Set[Tuple[str, str]] = set()
    for c in cals:
        own = str(c.get("owner") or "").lower()
        if c.get("read_only_reason") == "subscribed" or (c.get("writable") is False and _NOISE.search(str(c.get("name")))):
            continue
        if own != person and not include_shared:
            continue
        out.add((own, str(c["name"])))
    return out


def chosen_set(cals: List[dict], person: str, busy_json: Optional[List[dict]], include_shared: bool) -> Set[Tuple[str, str]]:
    if busy_json is None:
        return default_set(cals, person, include_shared)
    want = {(str(x.get("owner") or person).lower(), str(x.get("name") or "")) for x in busy_json if isinstance(x, dict)}
    known = {(str(c.get("owner") or "").lower(), str(c["name"])) for c in cals}
    return want & known                       # a calendar that no longer exists blocks nothing and is not an error


async def _events(owner: str, lo: datetime, hi: datetime, fresh: bool) -> List[dict]:
    """The owner's events over [lo, hi), from ONE cached window per owner (`window()`), single flight, 20 s (5 s when `fresh`).
    A range inside the window never costs a CalDAV read of its own, whatever dates a caller steps through; a range outside it (an
    owner's approval of an old request) is read directly and not cached."""
    w0, w1 = _window_bounds(owner)
    if lo >= w0 and hi <= w1:
        lo, hi, key = w0, w1, (owner, "window", "")
    else:
        key = (owner, lo.isoformat(), hi.isoformat())
    hit = _cache.get(key)
    age = time.time() - hit[0] if hit else 1e9
    if hit and age < (FRESH_S if fresh else CACHE_TTL_S):
        return hit[1]
    async with _lock(owner):                  # single flight: a burst of visitors costs one CalDAV read
        hit = _cache.get(key)
        age = time.time() - hit[0] if hit else 1e9
        if hit and age < (FRESH_S if fresh else CACHE_TTL_S):
            return hit[1]
        try:
            d = await brain.calendar_events(owner, lo.isoformat(), hi.isoformat())
        except ApiError as e:
            raise Unavailable(f"events: {e.code}") from None
        if not isinstance(d, dict) or d.get("calendar_errors"):
            raise Unavailable("events: calendar_errors")
        evs = [e for e in d.get("events") or [] if isinstance(e, dict)]
        if len(_cache) > 64:
            _cache.clear()
        _cache[key] = (time.time(), evs)
        return evs


def _window_bounds(owner: str) -> Tuple[datetime, datetime]:
    """From yesterday to the longest horizon of the owner's active types (plus two days), in UTC."""
    r = store.one("SELECT MAX(horizon_days) AS h FROM event_type WHERE owner=? AND active=1", (owner,))
    days = int(r["h"] or 30) if r is not None else 30
    now = datetime.now(UTC)
    day0 = datetime(now.year, now.month, now.day, tzinfo=UTC)
    return day0 - timedelta(days=2), day0 + timedelta(days=days + 3)


async def external(owner: str, et: Any, first: date, last: date, *, tz: str, fresh: bool = False,
                   exclude_uid: str = "") -> List[av.Interval]:
    """UTC busy intervals from the owner's calendars for the local days first..last (padded a day each side).
    `exclude_uid`: the event of the booking being checked or moved, which must not block itself."""
    z = av.zone(tz)
    lo = datetime.combine(first - timedelta(days=1), datetime.min.time(), tzinfo=z).astimezone(UTC)
    hi = datetime.combine(last + timedelta(days=2), datetime.min.time(), tzinfo=z).astimezone(UTC)
    cals = await calendars(owner)
    ticked = chosen_set(cals, owner, store.loads(et["busy_json"], None), bool(et["include_shared"]))
    evs = await _events(owner, lo, hi, fresh)
    if exclude_uid:
        evs = [e for e in evs if e.get("uid") != exclude_uid]
    return av.busy_intervals(evs, tz, calendars=ticked)


def own(owner: str, lo: datetime, hi: datetime, *, exclude_booking: str = "") -> List[av.Interval]:
    """Bookings that hold a slot and the owner's manual holds, as UTC intervals WITH their buffers."""
    a, b = int(lo.timestamp()), int(hi.timestamp())
    out: List[av.Interval] = []
    for r in store.rows(
            "SELECT id, block_start_utc, block_end_utc FROM booking WHERE owner=? AND status IN ('pending','confirming','confirmed') "
            "AND block_end_utc > ? AND block_start_utc < ?", (owner, a, b)):
        if r["id"] != exclude_booking:
            out.append((datetime.fromtimestamp(r["block_start_utc"], UTC), datetime.fromtimestamp(r["block_end_utc"], UTC)))
    for r in store.rows("SELECT start_utc, end_utc FROM hold WHERE owner=? AND end_utc > ? AND start_utc < ?", (owner, a, b)):
        out.append((datetime.fromtimestamp(r["start_utc"], UTC), datetime.fromtimestamp(r["end_utc"], UTC)))
    return out


def per_day(owner: str, tz: str, first: date, last: date, *, exclude_booking: str = "") -> Dict[date, int]:
    """Bookings that hold a slot, counted per local day of the owner (for `max_per_day`)."""
    z = av.zone(tz)
    lo = datetime.combine(first, datetime.min.time(), tzinfo=z)
    hi = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=z)
    out: Dict[date, int] = {}
    for r in store.rows("SELECT id, start_utc FROM booking WHERE owner=? AND status IN ('pending','confirming','confirmed') "
                        "AND start_utc >= ? AND start_utc < ?", (owner, int(lo.timestamp()), int(hi.timestamp()))):
        if r["id"] != exclude_booking:
            d = datetime.fromtimestamp(r["start_utc"], UTC).astimezone(z).date()
            out[d] = out.get(d, 0) + 1
    return out
