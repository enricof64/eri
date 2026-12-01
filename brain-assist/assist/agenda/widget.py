# SPDX-License-Identifier: AGPL-3.0-only
"""The «Briefing» chip of the phone's «ERI Brain» widget (SPEC §177).

`GET /v1/agenda/widget` gives the person's day in one small, deterministic
answer (no model): today's events, tasks due today or overdue, birthdays,
reminders due today, a weather line and, when the morning brief already
ran today, its first line. It reuses what the brief reads (`/v1/today`, the
person's own task store, the brief's weather line).

`fp` is a fingerprint of TODAY's agenda only (events: id, start, end, title,
place). The phone redraws when it changes; the server's watcher
([watch]) compares it with what each widget last fetched and sends that
phone a data-only push (`type: refresh`, never a notification) when the
calendar changed during the day. Only phones that fetched the widget with
their `device_id` are watched (an older app never gets a push it would show
as a notification), only between 06:00 and 23:00, at most every
`AGENDA_WIDGET_WATCH_S` (default 600 s) per person: one calendar read each.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

log = logging.getLogger("brain-assist.agenda")

MAX_EVENTS = 12
MAX_TASKS = 6
MAX_BIRTHDAYS = 6
MAX_REMINDERS = 4
WEATHER_TTL_S = 1800.0
SEEN_TTL_S = 24 * 3600.0
WATCH_HOURS = (6, 23)
_DEVICE_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_WEATHER: Dict[str, Any] = {"at": 0.0, "text": ""}
_LAST_WATCH: Dict[str, float] = {}
_LOCK = asyncio.Lock()


def watch_every_s() -> float:
    try:
        return max(120.0, float(os.getenv("AGENDA_WIDGET_WATCH_S", "600")))
    except ValueError:
        return 600.0


def _store_path() -> str:
    return os.getenv("AGENDA_WIDGET_STORE", "/data/agenda_widget.json")


def reset() -> None:
    _WEATHER.update(at=0.0, text="")
    _LAST_WATCH.clear()


# ── today's agenda, pure ────────────────────────────────────────────────────

def _dt(s: str, tz: Any) -> Optional[datetime]:
    try:
        d = datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T"))
    except ValueError:
        return None
    return d.astimezone(tz) if d.tzinfo else d.replace(tzinfo=tz)


def _day(s: str) -> Optional[date]:
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def today_events(events: Any, day: date, tz: Any) -> List[Dict[str, Any]]:
    """The events that touch `day` (an all-day `end` is exclusive), all-day
    first, then by start. Past ones stay: the phone hides what has ended, so
    the widget is right between two fetches."""
    out = []
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict):
            continue
        title = str(e.get("summary") or e.get("title") or "").strip()
        start = str(e.get("start") or "")
        if not title or not start:
            continue
        end = str(e.get("end") or "")
        place = str(e.get("location") or "").strip()[:120] or None
        uid = str(e.get("uid") or e.get("id") or "")
        if e.get("all_day") or len(start) == 10:
            d0 = _day(start)
            if d0 is None:
                continue
            d1 = _day(end) if end else None
            last = (d1 - timedelta(days=1)) if d1 and d1 > d0 else d0
            if not d0 <= day <= last:
                continue
            ts = datetime(day.year, day.month, day.day, tzinfo=tz).timestamp()
            out.append({"uid": uid, "title": title[:160], "place": place, "all_day": True,
                        "time": None, "end_time": None, "start_ts": int(ts), "end_ts": int(ts + 86400)})
            continue
        s = _dt(start, tz)
        if s is None:
            continue
        f = (_dt(end, tz) if end else None) or s
        if not s.date() <= day <= f.date():
            continue
        out.append({"uid": uid, "title": title[:160], "place": place, "all_day": False,
                    "time": s.strftime("%H:%M") if s.date() == day else "00:00",
                    "end_time": f.strftime("%H:%M") if f.date() == day and f > s else None,
                    "start_ts": int(s.timestamp()), "end_ts": int(f.timestamp())})
    out.sort(key=lambda x: (not x["all_day"], x["start_ts"], x["title"]))
    return out[:MAX_EVENTS]


def fingerprint(events: List[Dict[str, Any]]) -> str:
    """Of today's agenda: changes when an event is added, moved, renamed,
    relocated or cancelled; not with the clock."""
    rows = sorted([e["uid"], e["start_ts"], e["end_ts"], e["title"], e["place"] or "", e["all_day"]]
                  for e in events)
    raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _tasks(sec: Any, day: date) -> Dict[str, Any]:
    if not isinstance(sec, dict):
        return {"tasks": [], "more": 0}
    iso = day.isoformat()
    rows = []
    for t in sec.get("overdue") or []:
        if isinstance(t, dict) and str(t.get("title") or "").strip():
            rows.append((t, True))
    for t in sec.get("due_soon") or []:
        if isinstance(t, dict) and str(t.get("title") or "").strip() and str(t.get("due_date") or "")[:10] == iso:
            rows.append((t, False))
    seen, out = set(), []
    for t, overdue in rows:
        title = str(t["title"]).strip()[:160]
        if title.lower() in seen:
            continue
        seen.add(title.lower())
        due = str(t.get("due_date") or "")
        out.append({"id": str(t.get("ref") or t.get("id") or ""), "title": title, "overdue": overdue,
                    "time": due[11:16] if not overdue and len(due) >= 16 else None})
    return {"tasks": out[:MAX_TASKS], "more": max(0, len(out) - MAX_TASKS)}


def _birthdays(sec: Any) -> List[Dict[str, Any]]:
    out = []
    for b in sec if isinstance(sec, list) else []:
        if not isinstance(b, dict):
            continue
        name = str(b.get("name") or b.get("first_name") or b.get("nickname") or "").strip()
        if name:
            age = b.get("age")
            out.append({"id": str(b.get("id") or ""), "name": name[:80],
                        "age": age if isinstance(age, int) and not isinstance(age, bool) else None})
    return out[:MAX_BIRTHDAYS]


def _reminders(sec: Any, day: date) -> List[Dict[str, Any]]:
    iso = day.isoformat()
    out = []
    for r in sec if isinstance(sec, list) else []:
        if not isinstance(r, dict):
            continue
        when = str(r.get("next_expected_date") or r.get("date") or "")[:10]
        title = str(r.get("title") or r.get("description") or "").strip()
        if title and when == iso:
            out.append({"id": str(r.get("id") or ""), "title": title[:160]})
    return out[:MAX_REMINDERS]


def summary_line(brief: Any, day: date) -> Optional[str]:
    """The first line of today's morning brief, if it already ran today."""
    if not isinstance(brief, dict) or brief.get("date") != day.isoformat():
        return None
    for line in str(brief.get("text") or "").splitlines():
        line = line.strip().lstrip("-•* ").strip()
        if line:
            return line[:160]
    return None


def assemble(today: Dict[str, Any], now: datetime, *, weather: str = "",
             brief: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The widget's answer from `/v1/today` (+ own tasks), pure."""
    tz = now.tzinfo
    day = now.date()
    events = today_events(today.get("events"), day, tz)
    t = _tasks(today.get("tasks"), day)
    errors = [k for k in ("events", "tasks", "birthdays", "reminders")
              if isinstance(today.get(k), dict) and today[k].get("error")]
    b = brief if isinstance(brief, dict) else {}
    has_summary = summary_line(b, day)
    return {"date": day.isoformat(), "generated_at": int(now.timestamp()), "fp": fingerprint(events),
            "events": events, "tasks": t["tasks"], "tasks_more": t["more"],
            "birthdays": _birthdays(today.get("birthdays")),
            "reminders": _reminders(today.get("reminders"), day),
            "weather": (weather or "").strip()[:200] or None,
            "summary": has_summary,
            "conversation_id": b.get("conversation_id") if has_summary else None,
            "errors": errors}


# ── the endpoint ────────────────────────────────────────────────────────────

async def _weather_cached() -> str:
    from .. import jobs
    t = time.time()
    if t - _WEATHER["at"] < WEATHER_TTL_S:
        return _WEATHER["text"]
    text = await jobs._weather_line()
    _WEATHER.update(at=t, text=text)
    return text


async def build(uid: str, device_id: Optional[str]) -> Dict[str, Any]:
    from .. import brain, jobs, notify
    now = jobs._now()
    today = await brain.today(uid)
    today = await jobs._with_own_tasks(uid, today if isinstance(today, dict) else {}, now)
    weather = await _weather_cached()
    out = assemble(today, now, weather=weather, brief=notify.user_section(uid, "agenda").get("last_brief"))
    if device_id and _DEVICE_RE.match(device_id):
        await seen(uid, device_id, out["date"], out["fp"], time.time())
    return out


# ── the watcher: a data-only push when today's agenda changed ───────────────

def _load() -> Dict[str, Any]:
    try:
        with open(_store_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _save(d: Dict[str, Any]) -> None:
    p = _store_path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, separators=(",", ":"))
    os.replace(tmp, p)


async def seen(uid: str, device_id: str, day: str, fp: str, now: float) -> None:
    """A widget of `device_id` fetched `fp` of `day`: it is up to date."""
    async with _LOCK:
        d = _load()
        devs = d.setdefault(uid, {})
        devs[device_id] = {"seen": now, "day": day, "fp": fp}
        for k in [k for k, v in devs.items() if now - float(v.get("seen", 0)) > SEEN_TTL_S]:
            devs.pop(k, None)
        _save(d)


def stale_devices(devs: Dict[str, Any], day: str, fp: str, now: float) -> List[str]:
    """Which phones hold another agenda than `fp` and were not told yet."""
    out = []
    for dev, v in devs.items():
        if now - float(v.get("seen", 0)) > SEEN_TTL_S:
            continue
        if v.get("day") == day and v.get("fp") == fp:
            continue
        if v.get("pushed") == f"{day}:{fp}":
            continue
        out.append(dev)
    return sorted(out)


def due(uid: str, now: datetime, every_s: float) -> bool:
    if not WATCH_HOURS[0] <= now.hour < WATCH_HOURS[1]:
        return False
    return now.timestamp() - _LAST_WATCH.get(uid, 0.0) >= every_s


async def watch(now: Optional[datetime] = None) -> int:
    """One pass for every person with a watched widget; returns pushes sent."""
    from .. import brain, jobs, notify
    from ..errors import ApiError
    now = now or jobs._now()
    every = watch_every_s()
    sent = 0
    for uid, devs in _load().items():
        if not isinstance(devs, dict) or not devs or not due(uid, now, every):
            continue
        _LAST_WATCH[uid] = now.timestamp()
        day = now.date()
        d0 = datetime(day.year, day.month, day.day, tzinfo=now.tzinfo)
        try:
            r = await brain.calendar_events(uid, d0.isoformat(), (d0 + timedelta(days=1)).isoformat())
        except ApiError as e:
            log.info("widget watch %s: calendar unreadable (%s)", uid, e.code)
            continue
        fp = fingerprint(today_events(r.get("events"), day, now.tzinfo))
        targets = stale_devices(devs, day.isoformat(), fp, now.timestamp())
        for dev in targets:
            res = await notify.send_data(uid, {"type": "refresh", "title": "ERI Brain", "body": ""},
                                         device_id=dev, app="brain")
            if res.get("sent"):
                sent += 1
            async with _LOCK:
                cur = _load()
                if dev in cur.get(uid, {}):
                    cur[uid][dev]["pushed"] = f"{day.isoformat()}:{fp}"
                    _save(cur)
    return sent
