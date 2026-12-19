# SPDX-License-Identifier: MPL-2.0
"""Validation and shaping of what a person configures (profile, schedule, booking type) and of what a visitor submits.

Everything that crosses the boundary is checked here once: lengths, characters, ranges. The public page and the owner's
tools call the same functions, so «what is a valid type» has one definition.
"""
from __future__ import annotations

import re
from datetime import date, time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..agenda import availability as av
from ..errors import ApiError

HANDLE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,30})[a-z0-9]$")
SLUG = re.compile(r"^[a-z0-9](?:[a-z0-9-]{1,38})[a-z0-9]$")
# words that would shadow a fixed route of `/b/` or read like an administrative page
RESERVED = frozenset({"api", "static", "i", "m", "c", "admin", "login", "assist", "health", "robots", "favicon",
                      "ics", "booking", "book", "b", "new", "manage", "invite", "events", "slots"})
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_HHMM = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f  ]")
_EMAIL = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")

MAX_QUESTIONS = 5
MAX_SCHEDULE_WINDOWS = 6


def bad(field: str, msg: str) -> ApiError:
    return ApiError(422, "booking.invalid", f"{field}: {msg}")


def text(v: Any, field: str, limit: int, *, required: bool = False, multiline: bool = False) -> str:
    s = _CTRL.sub("", str(v if v is not None else ""))
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    if not multiline:
        s = " ".join(s.split())
    s = s.strip()
    if required and not s:
        raise bad(field, "required")
    if len(s) > limit:
        raise bad(field, f"at most {limit} characters")
    return s


def clip(v: Any, limit: int) -> str:
    """Lenient cleaning for visitor free text that is stored, never executed: strip, collapse, cut."""
    s = _CTRL.sub("", str(v if v is not None else "")).replace("\r\n", "\n").replace("\r", "\n")
    return s.strip()[:limit]


def email(v: Any) -> str:
    """ONE plain address: no display name, no list, no whitespace, no angle brackets. The stricter the better: this value
    is the only recipient the confirmation mail can ever have."""
    s = str(v or "").strip()
    if len(s) > 254 or not _EMAIL.match(s) or ".." in s or s.endswith(".") or s.split("@")[0].startswith("."):
        raise bad("email", "a valid address is required")
    local, dom = s.rsplit("@", 1)
    return f"{local}@{dom.lower()}"


def handle(v: Any) -> str:
    s = str(v or "").strip().lower()
    if not HANDLE.match(s) or s in RESERVED:
        raise bad("handle", "3-32 characters: a-z, 0-9 and «-» (not at the ends); not a reserved word")
    return s


def slug(v: Any) -> str:
    s = str(v or "").strip().lower()
    if not SLUG.match(s) or s in RESERVED:
        raise bad("slug", "3-40 characters: a-z, 0-9 and «-» (not at the ends); not a reserved word")
    return s


def hhmm(v: Any, field: str) -> time:
    m = _HHMM.match(str(v or ""))
    if not m:
        raise bad(field, "HH:MM")
    return time(int(m.group(1)), int(m.group(2)))


def windows(raw: Any, field: str) -> List[Tuple[str, str]]:
    """[["09:00","12:00"], ...] -> validated, sorted, non-overlapping. «24:00» is written «00:00» as an end time."""
    if raw is None:
        return []
    if not isinstance(raw, (list, tuple)) or len(raw) > MAX_SCHEDULE_WINDOWS:
        raise bad(field, f"at most {MAX_SCHEDULE_WINDOWS} windows")
    out: List[Tuple[time, time]] = []
    for w in raw:
        if not isinstance(w, (list, tuple)) or len(w) != 2:
            raise bad(field, "each window is [start, end]")
        a, b = hhmm(w[0], field), hhmm(w[1], field)
        if b != time(0, 0) and b <= a:
            raise bad(field, "a window ends after it starts")
        out.append((a, b))
    out.sort()
    for i in range(1, len(out)):
        prev_end = out[i - 1][1] if out[i - 1][1] != time(0, 0) else time(23, 59, 59)
        if out[i][0] < prev_end:
            raise bad(field, "windows must not overlap")
    return [(a.strftime("%H:%M"), b.strftime("%H:%M")) for a, b in out]


def weekly(raw: Any) -> Dict[str, List[Tuple[str, str]]]:
    if not isinstance(raw, dict):
        raise bad("weekly", "an object keyed by mon..sun")
    out: Dict[str, List[Tuple[str, str]]] = {}
    for k, v in raw.items():
        if k not in DAYS:
            raise bad("weekly", f"unknown day «{str(k)[:8]}»")
        out[k] = windows(v, f"weekly.{k}")
    return out


def tz(v: Any) -> str:
    try:
        av.zone(str(v or ""))
    except ValueError:
        raise bad("tz", "an IANA time zone, e.g. Europe/Paris") from None
    return str(v)


def day(v: Any, field: str = "day") -> date:
    try:
        return date.fromisoformat(str(v or "")[:10])
    except ValueError:
        raise bad(field, "YYYY-MM-DD") from None


def to_windows(weekly_json: Dict[str, Sequence[Sequence[str]]]) -> Dict[int, List[Tuple[time, time]]]:
    out: Dict[int, List[Tuple[time, time]]] = {}
    for i, k in enumerate(DAYS):
        out[i] = [(hhmm(a, k), hhmm(b, k)) for a, b in (weekly_json.get(k) or [])]
    return out


def to_windows_list(items: Sequence[Sequence[str]]) -> List[Tuple[time, time]]:
    return [(hhmm(a, "window"), hhmm(b, "window")) for a, b in items]


def integer(v: Any, field: str, lo: int, hi: int, default: Optional[int] = None) -> int:
    if v is None or v == "":
        if default is None:
            raise bad(field, "required")
        return default
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise bad(field, "a whole number") from None
    if not lo <= n <= hi:
        raise bad(field, f"{lo}..{hi}")
    return n


def questions(raw: Any) -> List[Dict[str, Any]]:
    if raw in (None, ""):
        return []
    if not isinstance(raw, list) or len(raw) > MAX_QUESTIONS:
        raise bad("questions", f"at most {MAX_QUESTIONS}")
    out, seen = [], set()
    for i, q in enumerate(raw):
        if not isinstance(q, dict):
            raise bad("questions", "each question is an object")
        qid = re.sub(r"[^a-z0-9_]", "", str(q.get("id") or f"q{i + 1}").lower())[:12] or f"q{i + 1}"
        if qid in seen:
            qid = f"q{i + 1}"
        seen.add(qid)
        out.append({"id": qid, "label": text(q.get("label"), "questions.label", 120, required=True),
                    "required": bool(q.get("required"))})
    return out


def calendars(raw: Any, field: str) -> Optional[List[Dict[str, str]]]:
    """None = the default set; otherwise a list of {owner, name} (owner may be empty = the person's own)."""
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 50:
        raise bad(field, "a list of {owner, name}")
    return [{"owner": text(c.get("owner"), field, 64).lower(), "name": text(c.get("name"), field, 120, required=True)}
            for c in raw if isinstance(c, dict)]
