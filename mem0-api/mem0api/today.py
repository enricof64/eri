"""Home aggregates: today and the timeline (/v1/today, /v1/timeline)."""

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional
from fastapi import APIRouter
from .identity import norm_user
from .journal import list_journal
from .sessions import list_sessions
from .calendar import _cal_local_tz, _calendar_events_scoped
from .tasks import _assist_internal_token, _may_see_tasks, _own_tasks, _task_due_day
from .crm import crm_birthdays_today, crm_list_reminders
from .swr import swr

router = APIRouter()

# ── /v1/today: aggregatore per la home "Oggi" della dashboard ────────────────
# Una chiamata → agenda, task, compleanni, reminder, ultima entry journal.
# Ogni sezione fallisce in isolamento: {error: ...} al posto dei dati.

@router.get("/v1/today")
async def today_overview(user_id: str = ""):
    from datetime import date as _date
    today_d = _date.today()
    user_id = norm_user(user_id)

    # Each section is kept per person (and per day, since "today" moves) with
    # its own freshness: a CalDAV round trip (1.3 s) every minute, tasks every
    # 10 s (and dropped on any task write through us), the CRM lists inside
    # crm.py. The slowest section no longer sets the page's latency, and the
    # one that is stale is served at once while it refreshes (`swr.py`).
    day = today_d.isoformat()

    def _events_now():
        tz = _cal_local_tz()
        d0 = datetime.combine(today_d, datetime.min.time()).replace(tzinfo=tz)
        # `user_id`: la home "Oggi" leggeva l'agenda del compose per chiunque.
        r = _calendar_events_scoped(user_id, start=d0.isoformat(),
                                    end=(d0 + timedelta(days=2)).isoformat())
        return r.get("events", [])

    async def _sec_events():
        return await swr(f"today:{user_id}:events:{day}", 60.0,
                         lambda: asyncio.to_thread(_events_now), max_stale=600.0)

    async def _sec_tasks():
        # The permission check stays OUTSIDE the cache: it depends on who asks.
        if not _may_see_tasks(user_id) or not _assist_internal_token():
            return {"overdue": [], "due_soon": [], "open_count": 0, "top": [], "configured": False}

        async def _fresh():
            # The person's OWN task store (brain-assist, SPEC §36.11). Same shape
            # as ever (overdue / due_soon / open_count / top; rows with id, title,
            # project_id, due_date, priority): the dashboard's Oggi and the phone's
            # Today screen read it. `id` is the task's ref, `project_id` its list.
            empty = {"overdue": [], "due_soon": [], "open_count": 0, "top": [], "configured": False}
            items = await _own_tasks(user_id, "false")
            if items is None:
                return empty
            slim = []
            for t in items:
                if not t.get("mine", True):      # somebody else's job on a shared list
                    continue
                slim.append({"id": t.get("id"), "title": t.get("title"),
                             "project_id": t.get("list_id"), "list": t.get("list") or "",
                             "due_date": _task_due_day(t), "priority": t.get("priority") or 0})
            today_s = today_d.isoformat()
            week_s = (today_d + timedelta(days=7)).isoformat()
            return {"overdue": sorted([t for t in slim if t["due_date"] and t["due_date"] < today_s],
                                      key=lambda t: t["due_date"]),
                    "due_soon": sorted([t for t in slim
                                        if t["due_date"] and today_s <= t["due_date"] <= week_s],
                                       key=lambda t: t["due_date"]),
                    "open_count": len(slim), "configured": True,
                    "top": sorted([t for t in slim if not t["due_date"]],
                                  key=lambda t: -t["priority"])[:5]}

        # keyed by person AND day: one person's cached list can never answer another
        return await swr(f"today:{user_id}:tasks:{day}", 10.0, _fresh, max_stale=120.0)

    async def _sec_birthdays():
        r = await crm_birthdays_today(user_id=user_id, tag="")
        return r.get("birthdays", [])

    async def _sec_reminders():
        r = await crm_list_reminders(user_id=user_id, days=7)
        return r.get("reminders", [])

    def _sec_journal():
        r = list_journal(user_id=user_id, limit=1)
        res = r.get("results", [])
        return res[0] if res else None

    keys = ["events", "tasks", "birthdays", "reminders", "journal"]
    results = await asyncio.gather(
        _sec_events(), _sec_tasks(), _sec_birthdays(),
        _sec_reminders(), asyncio.to_thread(_sec_journal),
        return_exceptions=True)
    out: Dict[str, Any] = {"date": today_d.isoformat(), "user_id": user_id}
    for k, v in zip(keys, results):
        out[k] = {"error": f"{type(v).__name__}: {v}"} if isinstance(v, Exception) else v
    return out


# ── /v1/timeline: vista storica cronologica multi-fonte su range arbitrario ──
# Aggrega journal, coding sessions, eventi calendario passati e task completati
# in un unico feed ordinato per data (più recente in cima). Come /v1/today ogni
# sezione fallisce in isolamento ({error: ...}); il fested 'items' unisce solo
# le sorgenti che hanno risposto.

@router.get("/v1/timeline")
async def timeline_overview(user_id: str = "",
                            start: Optional[str] = None,
                            end: Optional[str] = None):
    from datetime import date as _date
    user_id = norm_user(user_id)
    tl_end_d = _date.fromisoformat(end[:10]) if end else _date.today()
    tl_start_d = (_date.fromisoformat(start[:10]) if start
                  else tl_end_d - timedelta(days=30))
    start_s, end_s = tl_start_d.isoformat(), tl_end_d.isoformat()

    def _tl_journal():
        r = list_journal(user_id=user_id, date_from=start_s, date_to=end_s, limit=200)
        items = []
        for j in r.get("results", []):
            meta = j.get("metadata") or {}
            if "infra-daily" in (meta.get("tags") or []):
                continue
            text = re.sub(r"^\[\d{4}-\d{2}-\d{2}\]\s*", "", j.get("memory") or "")
            items.append({"type": "journal", "id": j.get("id"),
                          "date": (meta.get("date") or "")[:10],
                          "title": (meta.get("analysis") or {}).get("summary") if isinstance(meta.get("analysis"), dict) else None,
                          "text": text[:600], "meta": {"tags": meta.get("tags")}})
        return items

    def _tl_sessions():
        r = list_sessions(user_id=user_id, limit=200)
        items = []
        for s in r.get("results", []):
            day = (s.get("created_at") or "")[:10]
            if not day or day < start_s or day > end_s:
                continue
            meta = s.get("metadata") or {}
            items.append({"type": "coding_session", "id": s.get("id"), "date": day,
                          "title": meta.get("project"),
                          "text": (s.get("memory") or "")[:600],
                          "meta": {"project": meta.get("project"),
                                   "session_id": meta.get("session_id")}})
        return items

    def _tl_events():
        tz = _cal_local_tz()
        d0 = datetime.combine(tl_start_d, datetime.min.time()).replace(tzinfo=tz)
        d1 = datetime.combine(tl_end_d, datetime.max.time()).replace(tzinfo=tz)
        # Stessa correzione di /v1/today: la timeline di un utente non deve
        # essere fatta con l'agenda di un altro.
        r = _calendar_events_scoped(user_id, start=d0.isoformat(), end=d1.isoformat())
        items = []
        for e in r.get("events", []):
            day = (e.get("start") or "")[:10]
            if not day:
                continue
            items.append({"type": "event", "id": e.get("uid") or f"{day}-{e.get('summary','')}",
                          "date": day, "title": e.get("summary"),
                          "text": e.get("description") or "",
                          "meta": {"location": e.get("location"),
                                   "all_day": e.get("all_day"),
                                   "time": (e.get("start") or "")[11:16] if not e.get("all_day") else None}})
        return items

    async def _tl_done_tasks():
        if not _may_see_tasks(user_id) or not _assist_internal_token():
            return []
        items = []
        for t in await _own_tasks(user_id, "true") or []:
            day = str(t.get("completed_at") or "")[:10]
            if not day or day < start_s or day > end_s:
                continue
            items.append({"type": "task_done", "id": f"task-{t.get('id')}", "date": day,
                          "title": t.get("title"), "text": "",
                          "meta": {"project_id": t.get("list_id"), "list": t.get("list") or "",
                                   "priority": t.get("priority") or 0}})
        return items

    keys = ["journal", "sessions", "events", "tasks_done"]
    results = await asyncio.gather(
        asyncio.to_thread(_tl_journal), asyncio.to_thread(_tl_sessions),
        asyncio.to_thread(_tl_events), _tl_done_tasks(),
        return_exceptions=True)
    sections: Dict[str, Any] = {}
    items: List[Dict[str, Any]] = []
    for k, v in zip(keys, results):
        if isinstance(v, Exception):
            sections[k] = {"error": f"{type(v).__name__}: {v}"}
        else:
            sections[k] = {"count": len(v)}
            items.extend(v)
    # più recente in cima; a parità di giorno l'orario evento fa da tiebreak
    items.sort(key=lambda x: (x.get("date") or "", (x.get("meta") or {}).get("time") or ""),
               reverse=True)
    return {"user_id": user_id, "start": start_s, "end": end_s,
            "sections": sections, "items": items}
