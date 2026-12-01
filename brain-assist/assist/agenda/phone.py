# SPDX-License-Identifier: AGPL-3.0-only
"""Short-lived cache of the phone's calendar events (see the package doc).

In memory only, one entry per user, replaced by every upload. Expired
entries are purged on every access. Event fields are whitelisted and
clipped: whatever else the app might send is dropped here, before storage.
Nothing in this module logs event content.
"""
from __future__ import annotations

import os
import re
import threading
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional

MAX_EVENTS = 60
MAX_CALENDARS = 20
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}([T ][0-9:.]+(Z|[+-]\d{2}:?\d{2})?)?$")
_LOCK = threading.Lock()
_CACHE: Dict[str, Dict[str, Any]] = {}


def ttl_s() -> float:
    """Default and upper bound of an entry's life (`AGENDA_PHONE_TTL_S`,
    5 min .. 24 h, default 12 h)."""
    try:
        v = float(os.getenv("AGENDA_PHONE_TTL_S", "43200"))
    except ValueError:
        v = 43200.0
    return max(300.0, min(v, 86400.0))


def _clip(v: Any, n: int) -> str:
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(v or "")).strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def _when(v: Any) -> Optional[str]:
    s = str(v or "").strip()
    if not _ISO.match(s):
        return None
    try:
        if len(s) == 10:
            date.fromisoformat(s)
        else:
            datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return s


def clean_event(raw: Any) -> Optional[Dict[str, Any]]:
    """Only title, start, end, all_day, location, calendar. None if unusable."""
    if not isinstance(raw, dict):
        return None
    start = _when(raw.get("start"))
    if start is None:
        return None
    ev: Dict[str, Any] = {"title": _clip(raw.get("title"), 160) or "(senza titolo)", "start": start}
    end = _when(raw.get("end"))
    if end is not None:
        ev["end"] = end
    if raw.get("all_day") is True or len(start) == 10:
        ev["all_day"] = True
    loc = _clip(raw.get("location"), 120)
    if loc:
        ev["location"] = loc
    cal = _clip(raw.get("calendar"), 60)
    if cal:
        ev["calendar"] = cal
    return ev


def _purge(now: float) -> None:
    for k in [k for k, v in _CACHE.items() if v["expires_at"] <= now]:
        _CACHE.pop(k, None)


def put(user_id: str, events: List[Any], calendars: Optional[List[Any]] = None,
        ttl: Optional[float] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """Replace the user's entry. Returns its metadata (never the events)."""
    now = time.time() if now is None else now
    life = ttl_s() if ttl is None else max(60.0, min(float(ttl), ttl_s()))
    clean = [e for e in (clean_event(x) for x in (events or [])[:MAX_EVENTS]) if e is not None]
    clean.sort(key=lambda e: e["start"])
    cals = [c for c in (_clip(x, 60) for x in (calendars or [])[:MAX_CALENDARS]) if c]
    with _LOCK:
        _purge(now)
        _CACHE[user_id] = {"events": clean, "calendars": cals, "received_at": now,
                           "expires_at": now + life}
        return _meta(_CACHE[user_id])


def _meta(e: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if e is None:
        return {"present": False}
    return {"present": True, "count": len(e["events"]), "calendars": list(e["calendars"]),
            "received_at": e["received_at"], "expires_at": e["expires_at"]}


def status(user_id: str, now: Optional[float] = None) -> Dict[str, Any]:
    with _LOCK:
        _purge(time.time() if now is None else now)
        return _meta(_CACHE.get(user_id))


def _local_day(ev: Dict[str, Any], tz: Any) -> str:
    s = ev["start"]
    if ev.get("all_day") or len(s) == 10:
        return s[:10]
    d = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=tz)
    return d.astimezone(tz).date().isoformat()


def events_for(user_id: str, day: date, tz: Any, consume: bool,
               now: Optional[float] = None) -> Optional[List[Dict[str, Any]]]:
    """The events of `day` (local) or None when the phone sent nothing (still
    valid). `consume` drops the whole entry: the brief is its only use."""
    with _LOCK:
        _purge(time.time() if now is None else now)
        e = _CACHE.pop(user_id, None) if consume else _CACHE.get(user_id)
    if e is None:
        return None
    iso = day.isoformat()
    out = []
    for ev in e["events"]:
        try:
            if _local_day(ev, tz) == iso:
                out.append(dict(ev))
        except ValueError:
            continue
    return out


def forget(user_id: str) -> bool:
    with _LOCK:
        return _CACHE.pop(user_id, None) is not None


def reset() -> None:
    with _LOCK:
        _CACHE.clear()
