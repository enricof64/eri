# SPDX-License-Identifier: MPL-2.0
"""A birthday the person asked to be reminded of becomes ONE yearly event in their own calendar (eri-pim).

The per-contact switch is the tag `notifica-compleanno` (the contact card's "remind me of this person's birthday"). A contact
without it has no reminder anywhere. With it, and with `BIRTHDAY_CALENDAR_EVENTS=1` (OFF by default: it is the only place a
birthday is written to a calendar), this module keeps exactly one event per opted-in contact:

* the UID is `eri-birthday-<contact id>`: the same contact is always the same event (idempotent, a retry cannot duplicate it);
* all-day, `FREQ=YEARLY`, free (it never blocks time), no alarm: the notification is the `compleanni` job's, not the calendar's;
* the date changes on the card -> the event is replaced; the switch goes off (or the birthday is removed) -> the event is deleted;
* only an event whose UID carries the prefix is ever touched: nothing a person wrote can be changed or deleted here.

A leap-day birthday has its event in leap years only (the restricted repeat rule has no "last day of February").
Everything is best effort: a calendar that is missing or read-only is a status in the answer, never an error for the toggle.
"""
from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any, Dict, Optional

from fastapi import HTTPException

from . import pim_client as _pim

log = logging.getLogger("birthday_events")

UID_PREFIX = "eri-birthday-"
TAG = "notifica-compleanno"
_WINDOW_DAYS = 4 * 366 + 1      # a 29 February series shows up once in four years
_UNKNOWN_YEAR = 2000            # a leap year, so 29 February exists; the series is the same every year


def enabled() -> bool:
    return os.getenv("BIRTHDAY_CALENDAR_EVENTS", "").strip().lower() in ("1", "true", "yes", "on")


def calendar_name() -> str:
    return os.getenv("BIRTHDAY_CALENDAR_NAME", "Personale").strip() or "Personale"


def uid_for(contact_id: Any) -> str:
    return f"{UID_PREFIX}{int(contact_id)}"


def wanted(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The event of one `birthdays-today?all=1` row, or None when the row has no usable date."""
    try:
        month, day = int(row["month"]), int(row["day"])
        year = int(row.get("year") or _UNKNOWN_YEAR)
        start = date(year, month, day)
    except (KeyError, TypeError, ValueError):
        return None
    name = str(row.get("name") or row.get("first_name") or "").strip()
    return {"uid": uid_for(row["id"]), "summary": f"Birthday: {name}"[:200], "start": start.isoformat(), "month": month, "day": day}


def _same(have: Dict[str, Any], want: Dict[str, Any]) -> bool:
    s = str(have.get("start") or "")[:10]
    return have.get("summary") == want["summary"] and s[5:7] == f"{want['month']:02d}" and s[8:10] == f"{want['day']:02d}"


async def reconcile(act: Any, user_id: str, only_id: Optional[int] = None) -> Dict[str, Any]:
    """Make the calendar match the switch. `only_id` limits the writes to one contact (the toggle); None is every contact."""
    out: Dict[str, Any] = {"enabled": enabled(), "calendar": calendar_name(), "created": 0, "updated": 0, "deleted": 0, "unchanged": 0}
    if not enabled():
        out["status"] = "disabled"
        return out
    if not _pim.on("crm") or not _pim.on("calendar"):
        out["status"] = "needs_pim"
        return out
    try:
        rows = (await _pim.call(act, "GET", "/v1/crm/birthdays-today", params={"user_id": user_id, "tag": TAG, "all": "1"}) or {}).get("birthdays") or []
        today = date.today()
        listed = await _pim.call(act, "GET", "/v1/calendar/events", params={
            "user_id": user_id, "calendar": calendar_name(),
            "start": (today - timedelta(days=1)).isoformat(), "end": (today + timedelta(days=_WINDOW_DAYS)).isoformat()})
    except HTTPException as e:
        out["status"] = "error"
        out["error"] = f"{e.status_code}"
        return out
    have: Dict[str, Dict[str, Any]] = {}
    for ev in (listed or {}).get("events") or []:
        uid = str(ev.get("uid") or "")
        if uid.startswith(UID_PREFIX) and uid not in have:
            have[uid] = ev
    want: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        w = wanted(row)
        if w:
            want[w["uid"]] = w
    mine = uid_for(only_id) if only_id is not None else None
    try:
        for uid, w in want.items():
            if mine and uid != mine:
                continue
            cur = have.get(uid)
            if cur is not None and _same(cur, w):
                out["unchanged"] += 1
                continue
            if cur is not None:
                await _pim.call(act, "DELETE", f"/v1/calendar/events/{_pim.seg(uid)}", params={"user_id": user_id})
            try:
                await _pim.call(act, "POST", "/v1/calendar/events", body={
                    "user_id": user_id, "calendar": calendar_name(), "uid": uid, "summary": w["summary"], "start": w["start"],
                    "all_day": True, "transparent": True, "rrule": "FREQ=YEARLY"})
            except HTTPException as e:
                if e.status_code != 409 or (e.headers or {}).get("X-Error-Code") != "calendar.uid_exists":
                    raise
            out["updated" if cur is not None else "created"] += 1
        for uid in have:
            if uid in want or (mine and uid != mine):
                continue
            await _pim.call(act, "DELETE", f"/v1/calendar/events/{_pim.seg(uid)}", params={"user_id": user_id})
            out["deleted"] += 1
    except HTTPException as e:
        out["status"] = "error"
        out["error"] = f"{e.status_code}:{(e.headers or {}).get('X-Error-Code') or ''}".rstrip(":")
        log.warning("birthday events: write refused (%s)", out["error"])
        return out
    out["status"] = "ok"
    return out


