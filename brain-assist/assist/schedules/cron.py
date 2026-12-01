# SPDX-License-Identifier: AGPL-3.0-only
"""Five-field cron expressions and the presets of the UI, timezone-aware.

`minute hour day-of-month month day-of-week`, with `*`, lists, ranges, steps
(`*/15`, `1-5/2`), month and weekday names (`jan`, `mon`), weekday 0 or 7 =
Sunday. As in classic cron, when BOTH day fields are restricted a day matches
if EITHER does.

Times are wall-clock times in the configured timezone:
- a time that does not exist (spring-forward gap) is shifted forward by the
  length of the gap (02:30 -> 03:30), once;
- a time that exists twice (fall-back) runs once, at the first occurrence.
No dependency: the parser is small and the search is bounded.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, Optional
from zoneinfo import ZoneInfo

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DAYS = {d: i for i, d in enumerate(["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}
DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SEARCH_DAYS = 366 * 5


class CronError(ValueError):
    pass


def _field(raw: str, lo: int, hi: int, names: Optional[Dict[str, int]] = None) -> FrozenSet[int]:
    out = set()
    for part in raw.split(","):
        part = part.strip().lower()
        if not part:
            raise CronError("empty list item")
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            if not s.isdigit() or int(s) < 1:
                raise CronError(f"bad step {s!r}")
            step = int(s)
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            a, b = _value(x, names, lo, hi), _value(y, names, lo, hi)
            if a > b:
                raise CronError(f"bad range {part!r}")
        else:
            a = _value(part, names, lo, hi)
            b = hi if step > 1 else a
        out.update(range(a, b + 1, step))
    return frozenset(out)


def _value(v: str, names: Optional[Dict[str, int]], lo: int, hi: int) -> int:
    if names and v in names:
        return names[v]
    if not v.isdigit():
        raise CronError(f"bad value {v!r}")
    n = int(v)
    if not lo <= n <= hi:
        raise CronError(f"value {n} out of range {lo}-{hi}")
    return n


@dataclass(frozen=True)
class Cron:
    expr: str
    minutes: FrozenSet[int]
    hours: FrozenSet[int]
    dom: FrozenSet[int]
    months: FrozenSet[int]
    dow: FrozenSet[int]          # 0 = Sunday
    dom_any: bool
    dow_any: bool

    @staticmethod
    def parse(expr: str) -> "Cron":
        parts = (expr or "").split()
        if len(parts) != 5:
            raise CronError("a cron expression has 5 fields: minute hour day month weekday")
        m, h, d, mo, wd = parts
        dow = _field(wd, 0, 7, DAYS)
        dow = frozenset(0 if x == 7 else x for x in dow)
        return Cron(" ".join(parts), _field(m, 0, 59), _field(h, 0, 23), _field(d, 1, 31),
                    _field(mo, 1, 12, MONTHS), dow, d.strip() == "*", wd.strip() == "*")

    def _day_ok(self, d: date) -> bool:
        if d.month not in self.months:
            return False
        dom_ok = d.day in self.dom
        dow_ok = ((d.weekday() + 1) % 7) in self.dow
        if self.dom_any and self.dow_any:
            return True
        if self.dom_any:
            return dow_ok
        if self.dow_any:
            return dom_ok
        return dom_ok or dow_ok

    def next_after(self, ts: float, tz: str) -> Optional[float]:
        """First run strictly after `ts` (epoch seconds), or None."""
        zone = ZoneInfo(tz)
        start = datetime.fromtimestamp(ts, zone).replace(tzinfo=None)
        day = start.date()
        for _ in range(SEARCH_DAYS):
            if self._day_ok(day):
                for hh in sorted(self.hours):
                    for mm in sorted(self.minutes):
                        cand = _instant(datetime(day.year, day.month, day.day, hh, mm), zone)
                        if cand > ts:
                            return cand
            day += timedelta(days=1)
        return None

    def upcoming(self, ts: float, tz: str, n: int) -> List[float]:
        out: List[float] = []
        cur = ts
        for _ in range(n):
            nxt = self.next_after(cur, tz)
            if nxt is None:
                break
            out.append(nxt)
            cur = nxt
        return out


def _instant(naive: datetime, zone: ZoneInfo) -> float:
    """Epoch of a wall-clock time; a non-existent time is shifted by the gap."""
    aware = naive.replace(tzinfo=zone, fold=0)
    utc = aware.astimezone(timezone.utc)
    back = utc.astimezone(zone).replace(tzinfo=None)
    if back != naive:            # in the spring-forward gap: first instant after it
        aware2 = naive.replace(tzinfo=zone, fold=1)
        return max(utc.timestamp(), aware2.astimezone(timezone.utc).timestamp())
    return utc.timestamp()


# ── presets ─────────────────────────────────────────────────────────────────

def _hhmm(v: Any) -> tuple:
    s = str(v or "").strip()
    try:
        hh, mm = s.split(":")
        h, m = int(hh), int(mm)
    except ValueError:
        raise CronError("time must be HH:MM")
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise CronError("time must be HH:MM")
    return h, m


def to_cron(spec: Dict[str, Any]) -> str:
    """UI preset -> cron expression.

    - `{"kind": "daily", "time": "08:00"}`
    - `{"kind": "weekly", "days": ["mon"], "time": "08:00"}`
    - `{"kind": "hourly", "every_hours": 4, "minute": 0}` (every N hours from midnight)
    - `{"kind": "cron", "cron": "0 8 * * 1"}`
    """
    kind = str((spec or {}).get("kind") or "").strip().lower()
    if kind == "daily":
        h, m = _hhmm(spec.get("time"))
        return f"{m} {h} * * *"
    if kind == "weekly":
        days = [str(d).strip().lower()[:3] for d in spec.get("days") or []]
        if not days or any(d not in DAYS for d in days):
            raise CronError("weekly needs days among mon,tue,wed,thu,fri,sat,sun")
        h, m = _hhmm(spec.get("time"))
        nums = sorted({DAYS[d] for d in days})
        return f"{m} {h} * * {','.join(str(n) for n in nums)}"
    if kind == "hourly":
        try:
            n = int(spec.get("every_hours"))
            minute = int(spec.get("minute") or 0)
        except (TypeError, ValueError):
            raise CronError("hourly needs every_hours (1-24)")
        if not 1 <= n <= 24 or not 0 <= minute <= 59:
            raise CronError("hourly needs every_hours 1-24 and minute 0-59")
        return f"{minute} {'*' if n == 1 else ('0' if n == 24 else f'*/{n}')} * * *"
    if kind == "cron":
        expr = str(spec.get("cron") or "").strip()
        Cron.parse(expr)
        return " ".join(expr.split())
    raise CronError("schedule kind must be daily, weekly, hourly or cron")


def min_gap(c: Cron, tz: str, now: float, n: int = 24) -> Optional[float]:
    """Smallest gap between the next `n` runs (None with fewer than 2)."""
    runs = c.upcoming(now, tz, n)
    if len(runs) < 2:
        return None
    return min(b - a for a, b in zip(runs, runs[1:]))
