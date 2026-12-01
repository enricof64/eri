# SPDX-License-Identifier: AGPL-3.0-only
"""Per-user preferences of the morning brief.

`enabled` and `time` ARE the existing `briefing_enabled` / `briefing_time`
of `notify.py` (one source of truth, already used by the briefing job); the
rest lives in the same file, block `agenda`:

- `days`: weekdays it is sent on, 0 = Monday … 6 = Sunday (default: all);
- `sections`: which parts the brief contains (default: all of SECTIONS);
- `phone_calendar`: the user lets the app upload the phone's work-calendar
  events for the brief (default off; the app also needs READ_CALENDAR and
  the calendars ticked ON THE PHONE — their names are not stored here);
- `work_in_brief`: the person lets the brief carry work information from
  their work spaces (SPEC §56, owner decision 1: off by default). Stored now;
  the brief reads it when work spaces have something to say (Phase 2:
  assigned tickets, work meetings) — never written to personal memory.
- `work_in_brief_spaces`: which work spaces (ids; empty = all of the
  person's) — SPEC §71.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from .. import notify
from ..errors import ApiError

BLOCK = "agenda"
SECTIONS = ("events", "work", "tasks", "weather", "dinner", "shopping", "mail", "reminders", "sleep")
ALL_DAYS = (0, 1, 2, 3, 4, 5, 6)
# The host cron of the briefing job runs every 15 min in this window
# (docs/brain-assist/SPEC.md §P9 jobs): a time outside it is never reached.
WINDOW = ("06:00", "11:00")


def get(user_id: str) -> Dict[str, Any]:
    base = notify.user_prefs(user_id)
    raw = notify.user_section(user_id, BLOCK)
    days = raw.get("days")
    days = sorted({int(d) for d in days if isinstance(d, int) and 0 <= d <= 6}) \
        if isinstance(days, list) else list(ALL_DAYS)
    secs = raw.get("sections")
    secs = [s for s in SECTIONS if s in secs] if isinstance(secs, list) else list(SECTIONS)
    return {"enabled": base["briefing_enabled"], "time": base["briefing_time"], "days": days,
            "sections": secs, "phone_calendar": bool(raw.get("phone_calendar", False)),
            "work_in_brief": bool(raw.get("work_in_brief", False)),
            "work_in_brief_spaces": [s for s in raw.get("work_in_brief_spaces") or [] if isinstance(s, str)],
            "conversation_id": raw.get("conversation_id")}


def _days(v: Any) -> List[int]:
    if isinstance(v, str):
        named = {"all": list(ALL_DAYS), "weekdays": [0, 1, 2, 3, 4], "weekend": [5, 6]}
        if v not in named:
            raise ApiError(422, "agenda.days", "days: a list of 0-6 (0 = Monday) or all/weekdays/weekend")
        return named[v]
    if not isinstance(v, list) or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6
                                          for d in v):
        raise ApiError(422, "agenda.days", "days: a list of 0-6 (0 = Monday) or all/weekdays/weekend")
    return sorted(set(v))


def _sections(v: Any) -> List[str]:
    if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
        raise ApiError(422, "agenda.sections", f"sections: a list of {', '.join(SECTIONS)}")
    bad = [s for s in v if s not in SECTIONS]
    if bad:
        raise ApiError(422, "agenda.sections", f"unknown section '{bad[0][:20]}' (use {', '.join(SECTIONS)})")
    return [s for s in SECTIONS if s in v]


async def put(user_id: str, *, enabled: Optional[bool] = None, time: Optional[str] = None,
              days: Any = None, sections: Any = None,
              phone_calendar: Optional[bool] = None,
              work_in_brief: Optional[bool] = None,
              work_in_brief_spaces: Any = None) -> Dict[str, Any]:
    block: Dict[str, Any] = {}
    if work_in_brief_spaces is not None:
        from .work import clean_spaces
        block["work_in_brief_spaces"] = clean_spaces(work_in_brief_spaces)
    if days is not None:
        block["days"] = _days(days)
    if sections is not None:
        block["sections"] = _sections(sections)
    if phone_calendar is not None:
        block["phone_calendar"] = bool(phone_calendar)
    if work_in_brief is not None:
        block["work_in_brief"] = bool(work_in_brief)
    if time is not None and not (WINDOW[0] <= time <= WINDOW[1]):
        raise ApiError(422, "agenda.time", f"time must be between {WINDOW[0]} and {WINDOW[1]}")
    if enabled is not None or time is not None:
        await notify.set_user_prefs(user_id, briefing_time=time, briefing_enabled=enabled)
    if block:
        await notify.set_user_section(user_id, BLOCK, block)
    return get(user_id)


async def remember_conversation(user_id: str, cid: str) -> None:
    await notify.set_user_section(user_id, BLOCK, {"conversation_id": cid})
