# SPDX-License-Identifier: AGPL-3.0-only
"""OpenStreetMap `opening_hours`: is it open now, and until when? (SPEC §40.3)

A small evaluator for the subset of the syntax that covers almost every shop
and restaurant in OSM (https://wiki.openstreetmap.org/wiki/Key:opening_hours):

    24/7
    Mo-Fr 08:00-12:30,14:30-19:00; Sa 09:00-12:00; Su,PH off
    Tu-Su 19:00-02:00                       (past midnight)
    Jun-Sep Mo-Su 10:00-23:00; Oct-May Mo-Su 10:00-19:00
    Mo-Sa 09:00+                            (open end)
    Mo-Fr 09:00-18:00, Sa 10:00-12:00       (additional rule)

Anything else (week numbers, sunrise/sunset, "Sa[1]", fixed dates, "||",
holidays of a region) makes `evaluate` return None: "unknown" is an honest
answer, a wrong "open" sends someone to a closed pharmacy. Why not a library:
the Python ports of opening_hours.js are unmaintained, and this subset is
~200 lines with tests (tests/test_places.py).

Semantics (as in opening_hours.js): rules separated by `;` are applied in
order and a later rule replaces the earlier ones on the days it selects; a
rule after `,` adds to them. A span that ends past midnight belongs to the
day it starts on. `PH` matches the public holidays of the place's country
(`public_holiday`), when it is one we know.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, List, Optional, Set, Tuple

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]

_TOKEN = re.compile(
    r"\s*(?:"
    r"(?P<span>\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}\+?)"
    r"|(?P<openend>\d{1,2}:\d{2}\+)"
    r"|(?P<always>24/7)"
    r"|(?P<wd>Mo|Tu|We|Th|Fr|Sa|Su|PH|SH)(?![a-z])"
    r"|(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)(?![a-z])"
    r"|(?P<kw>off|closed|open|unknown)(?![a-z])"
    r"|(?P<comment>\"[^\"]*\")"
    r"|(?P<dash>-)"
    r"|(?P<comma>,)"
    r")")

DAY_MIN = 24 * 60


class Unsupported(ValueError):
    pass


@dataclass
class Rule:
    months: Optional[Set[int]] = None      # 1..12, None = every month
    days: Optional[Set[int]] = None        # 0..6, None = every day (unless ph)
    ph: bool = False                       # selects public holidays
    spans: List[Tuple[int, int]] = field(default_factory=list)   # minutes; end may be > 1440
    state: str = "open"                    # open | closed | unknown
    additive: bool = False
    open_end: bool = False

    def selects(self, d: date, is_holiday: Callable[[date], bool]) -> bool:
        if self.months is not None and d.month not in self.months:
            return False
        if self.days is None and not self.ph:
            return True
        return (self.days is not None and d.weekday() in self.days) or (self.ph and is_holiday(d))


def _norm(spec: str) -> str:
    s = (spec or "").strip().replace("–", "-").replace("—", "-").replace(" ", " ")
    # common sloppy spellings: "mo-fr", "MO-FR", "ph off"
    return re.sub(r"\b(mo|tu|we|th|fr|sa|su|ph|sh)\b",
                  lambda m: m.group(1).upper() if m.group(1).lower() in ("ph", "sh")
                  else m.group(1).capitalize(), s, flags=re.I)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.strip().split(":")
    h_i, m_i = int(h), int(m)
    if h_i > 48 or m_i > 59:
        raise Unsupported(hhmm)
    return h_i * 60 + m_i


def _tokens(text: str) -> List[Tuple[str, str]]:
    out, pos, text = [], 0, text.rstrip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise Unsupported(text[pos:pos + 12])
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind)))
        pos = m.end()
    return out


def _selector(tokens: List[Tuple[str, str]], i: int, kind: str, names: List[str]) -> Tuple[Set[int], bool, int]:
    """A list like `Mo-We,Fr,PH` from position i: (indexes, has_ph, next i)."""
    sel: Set[int] = set()
    ph = False
    while i < len(tokens) and tokens[i][0] == kind:
        v = tokens[i][1]
        if v in ("PH", "SH"):
            if v == "SH":
                raise Unsupported("SH")        # school holidays: not known here
            ph = True
            i += 1
        elif i + 2 < len(tokens) and tokens[i + 1][0] == "dash" and tokens[i + 2][0] == kind:
            a, b = names.index(v), names.index(tokens[i + 2][1])
            k = a
            while True:
                sel.add(k)
                if k == b:
                    break
                k = (k + 1) % len(names)       # Fr-Mo and Nov-Feb wrap around
            i += 3
        else:
            sel.add(names.index(v))
            i += 1
        if i + 1 < len(tokens) and tokens[i][0] == "comma" and tokens[i + 1][0] == kind:
            i += 1
        else:
            break
    return sel, ph, i


def parse(spec: str) -> List[Rule]:
    """The rules of `spec`; raises Unsupported outside the subset."""
    s = _norm(spec)
    if not s:
        raise Unsupported("empty")
    if "||" in s:
        raise Unsupported("fallback rule")
    rules: List[Rule] = []
    for part in s.split(";"):
        part = part.strip()
        if not part:
            continue
        toks = _tokens(part)
        i, additive = 0, False
        while i < len(toks):
            r = Rule(additive=additive)
            if toks[i][0] == "always":
                r.spans = [(0, DAY_MIN)]
                i += 1
            else:
                if toks[i][0] == "mon":
                    months, _ph, i = _selector(toks, i, "mon", MONTHS)
                    r.months = {m + 1 for m in months}
                if i < len(toks) and toks[i][0] == "wd":
                    days, ph, i = _selector(toks, i, "wd", DAYS)
                    r.days = days or None
                    r.ph = ph
                    if r.days is None and not ph:
                        raise Unsupported("weekday")
                while i < len(toks) and toks[i][0] in ("span", "openend"):
                    raw = toks[i][1]
                    if toks[i][0] == "openend":
                        a = _minutes(raw.rstrip("+"))
                        r.spans.append((a, DAY_MIN))
                        r.open_end = True
                    else:
                        a_s, b_s = re.split(r"\s*-\s*", raw.rstrip("+"))
                        a, b = _minutes(a_s), _minutes(b_s)
                        if a >= DAY_MIN:
                            raise Unsupported(raw)
                        if b <= a:
                            b += DAY_MIN               # past midnight
                        r.spans.append((a, b))
                        r.open_end = r.open_end or raw.endswith("+")
                    i += 1
                    if i + 1 < len(toks) and toks[i][0] == "comma" and toks[i + 1][0] in ("span", "openend"):
                        i += 1
            if i < len(toks) and toks[i][0] == "kw":
                kw = toks[i][1]
                r.state = "closed" if kw in ("off", "closed") else kw
                i += 1
            if i < len(toks) and toks[i][0] == "comment":
                if not r.spans and r.state == "open":
                    r.state = "unknown"                 # «"su appuntamento"» alone
                i += 1
            if r.state == "open" and not r.spans:
                if r.months is None and r.days is None and not r.ph:
                    raise Unsupported(part)
                r.spans = [(0, DAY_MIN)]               # "Mo-Fr" alone = all day
            rules.append(r)
            if i < len(toks):
                if toks[i][0] != "comma":
                    raise Unsupported(part)
                i += 1
                additive = True
                if i >= len(toks):
                    raise Unsupported(part)
    if not rules:
        raise Unsupported(spec)
    return rules


# ── public holidays (national, the common countries) ───────────────────────

def _easter(y: int) -> date:
    """Gregorian Easter Sunday (anonymous algorithm)."""
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    lv = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * lv) // 451
    month = (h + lv - 7 * m + 114) // 31
    day = ((h + lv - 7 * m + 114) % 31) + 1
    return date(y, month, day)


_FIXED = {
    "it": [(1, 1), (1, 6), (4, 25), (5, 1), (6, 2), (8, 15), (11, 1), (12, 8), (12, 25), (12, 26)],
    "fr": [(1, 1), (5, 1), (5, 8), (7, 14), (8, 15), (11, 1), (11, 11), (12, 25)],
    "de": [(1, 1), (5, 1), (10, 3), (12, 25), (12, 26)],
    "es": [(1, 1), (1, 6), (5, 1), (8, 15), (10, 12), (11, 1), (12, 6), (12, 8), (12, 25)],
    "ch": [(1, 1), (8, 1), (12, 25)],
}
# offsets from Easter Sunday
_MOVABLE = {"it": [1], "fr": [1, 39, 50], "de": [-2, 1, 39, 50], "es": [-2], "ch": [39]}


def public_holiday(country: str) -> Callable[[date], bool]:
    """A test for the national public holidays of `country` (ISO code). An
    unknown country never has a holiday: a `PH` rule then never applies,
    which is said in the result as uncertainty (see `evaluate`)."""
    cc = (country or "").strip().lower()
    if cc not in _FIXED:
        return lambda d: False

    def test(d: date) -> bool:
        if (d.month, d.day) in _FIXED[cc]:
            return True
        e = _easter(d.year)
        return any(d == e + timedelta(days=o) for o in _MOVABLE.get(cc, []))
    return test


def holidays_known(country: str) -> bool:
    return (country or "").strip().lower() in _FIXED


# ── evaluation ─────────────────────────────────────────────────────────────

@dataclass
class Status:
    open: bool
    change: Optional[datetime] = None     # closes at (open) / opens at (closed); None = not soon
    open_end: bool = False                # open, closing time not given ("09:00+")
    always: bool = False                  # open around the clock


HORIZON_DAYS = 8


def _day_intervals(rules: List[Rule], d: date, is_holiday) -> Optional[Tuple[List[Tuple[int, int]], bool]]:
    """(spans of the day in minutes from its midnight, open_end) or None = unknown."""
    spans: List[Tuple[int, int]] = []
    unknown = open_end = False
    for r in rules:
        if not r.selects(d, is_holiday):
            continue
        if not r.additive:
            spans, unknown, open_end = [], False, False
        if r.state == "unknown":
            unknown = True
        elif r.state == "open":
            spans += r.spans
            open_end = open_end or r.open_end
    return None if unknown else (spans, open_end)


def evaluate(spec: str, now: datetime, is_holiday: Optional[Callable[[date], bool]] = None) -> Optional[Status]:
    """Open now? None = unknown (unsupported syntax, "unknown", a comment)."""
    try:
        rules = parse(spec)
    except (Unsupported, ValueError):
        return None
    hol = is_holiday or (lambda d: False)
    base = datetime(now.year, now.month, now.day, tzinfo=now.tzinfo) - timedelta(days=1)
    ivals: List[Tuple[datetime, datetime, bool]] = []
    for k in range(HORIZON_DAYS + 2):
        d = (base + timedelta(days=k)).date()
        got = _day_intervals(rules, d, hol)
        if got is None:
            if k in (0, 1):
                return None                    # today/yesterday unknown: no claim
            continue
        spans, oe = got
        day0 = base + timedelta(days=k)
        for a, b in spans:
            ivals.append((day0 + timedelta(minutes=a), day0 + timedelta(minutes=b), oe and b == DAY_MIN))
    ivals.sort()
    merged: List[List] = []
    for a, b, oe in ivals:
        if merged and a <= merged[-1][1]:
            if b >= merged[-1][1]:
                merged[-1][1], merged[-1][2] = b, oe
        else:
            merged.append([a, b, oe])
    horizon = base + timedelta(days=HORIZON_DAYS + 2)
    for a, b, oe in merged:
        if a <= now < b:
            if b >= horizon - timedelta(days=1):
                return Status(True, None, always=True)
            return Status(True, b, open_end=oe)
    nxt = next((a for a, _b, _oe in merged if a > now), None)
    return Status(False, nxt)


def describe(st: Optional[Status], now: datetime) -> str:
    """«aperto, chiude alle 19:30», «chiuso, apre domani alle 08:00», "" = unknown."""
    if st is None:
        return ""
    if st.open:
        if st.always:
            return "aperto 24 ore su 24"
        if st.open_end or st.change is None:
            return "aperto (chiusura non indicata)"
        return f"aperto, chiude {_when(st.change, now, closing=True)}"
    if st.change is None:
        return "chiuso"
    return f"chiuso, apre {_when(st.change, now)}"


def _when(t: datetime, now: datetime, closing: bool = False) -> str:
    hhmm = t.strftime("%H:%M")
    days = (t.date() - now.date()).days
    if t.hour == 0 and t.minute == 0 and closing:
        prev = t - timedelta(days=1)
        return "a mezzanotte" if days <= 1 else f"{_GIORNI[prev.weekday()]} a mezzanotte"
    if days == 0:
        return f"alle {hhmm}"
    if days == 1:
        if closing and t.hour < 6:
            return f"alle {hhmm} (dopo mezzanotte)"
        return f"domani alle {hhmm}"
    return f"{_GIORNI[t.weekday()]} alle {hhmm}"
