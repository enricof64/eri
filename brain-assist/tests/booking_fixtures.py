# SPDX-License-Identifier: MPL-2.0
"""Shared doubles for the ERI Booking suites: an in-memory eri-brain-api calendar and a few builders. Fictional people only."""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from assist import http

UTC = timezone.utc
UID_PATH = re.compile(r"^/v1/calendar/events/([^/]+)$")


class FakeCalendar:
    """What eri-brain-api answers on /v1/calendar/*, for one person's agenda; records every write."""

    def __init__(self, fake, user: str = "erin", calendars: Optional[List[dict]] = None):
        self.fake, self.user = fake, user
        self.calendars = calendars if calendars is not None else [
            {"name": "Personal", "url": "u1", "owner": user, "writable": True, "read_only_reason": ""},
            {"name": "Bookings", "url": "u2", "owner": user, "writable": True, "read_only_reason": ""},
            {"name": "Holidays", "url": "u3", "owner": user, "writable": False, "read_only_reason": "subscribed"},
            {"name": "Family", "url": "u4", "owner": "family", "writable": True, "read_only_reason": ""}]
        self.events: List[Dict[str, Any]] = []
        self.writes: List[dict] = []                    # POST bodies
        self.patches: List[dict] = []
        self.deleted: List[str] = []
        self.fail_create: Optional[int] = None          # HTTP status to answer on create
        self.calendar_errors = False
        self.read_status = 200
        self.ignore_uid = False                         # an eri-brain-api older than SPEC 951: `uid` is ignored
        self.event_reads = 0
        fake.routes["GET mem0/v1/calendar/calendars"] = self._calendars
        fake.routes["GET mem0/v1/calendar/events"] = self._list
        fake.routes["POST mem0/v1/calendar/events"] = self._create
        orig = fake.handler

        def handler(req: httpx.Request) -> httpx.Response:
            m = UID_PATH.match(req.url.path) if req.url.host == "mem0" else None
            if m:
                return self._by_uid(req, m.group(1))
            return orig(req)
        http.reset(httpx.MockTransport(handler))

    # ── routes ──
    def _calendars(self, req):
        assert req.url.params["user_id"] == self.user
        if self.read_status != 200:
            return httpx.Response(self.read_status, json={"detail": "down"})
        return httpx.Response(200, json={"calendars": self.calendars})

    def _list(self, req):
        assert req.url.params["user_id"] == self.user
        self.event_reads += 1
        if self.read_status != 200:
            return httpx.Response(self.read_status, json={"detail": "down"})
        body: Dict[str, Any] = {"events": list(self.events), "count": len(self.events)}
        if self.calendar_errors:
            body["calendar_errors"] = ["Personal: boom"]
        return httpx.Response(200, json=body)

    def _create(self, req):
        body = json.loads(req.content)
        self.writes.append(body)
        assert body["user_id"] == self.user
        if self.fail_create:
            return httpx.Response(self.fail_create, json={"detail": "x"}, headers={"X-Error-Code": "calendar.write_failed"})
        if body.get("uid") and any(e["uid"] == body["uid"] for e in self.events):
            return httpx.Response(409, json={"detail": "x"}, headers={"X-Error-Code": "calendar.uid_exists"})
        ev = {"uid": f"gen-{len(self.events)}" if self.ignore_uid else (body.get("uid") or f"gen-{len(self.events)}"), "calendar": body.get("calendar") or "Personal",
              "owner": body.get("calendar_owner") or self.user, "summary": body["summary"], "start": body["start"],
              "end": body.get("end", ""), "all_day": False, "location": body.get("location", ""),
              "description": body.get("description", ""), "transparent": False}
        self.events.append(ev)
        return httpx.Response(200, json=ev)

    def _by_uid(self, req, uid):
        ev = next((e for e in self.events if e["uid"] == uid), None)
        if req.method == "GET":
            return httpx.Response(200, json=ev) if ev else httpx.Response(404, json={"detail": "nf"})
        if ev is None:
            return httpx.Response(404, json={"detail": "nf"})
        if req.method == "DELETE":
            self.events.remove(ev)
            self.deleted.append(uid)
            return httpx.Response(200, json={"deleted": uid})
        if req.method == "PATCH":
            body = json.loads(req.content)
            self.patches.append(body)
            ev.update({k: v for k, v in body.items() if k in ("summary", "start", "end", "location", "description")})
            return httpx.Response(200, json=ev)
        return httpx.Response(405)

    # ── builders ──
    def busy(self, start: datetime, end: datetime, *, calendar="Personal", owner=None, transparent=False, uid=None):
        self.events.append({"uid": uid or f"ext-{len(self.events)}", "calendar": calendar, "owner": owner or self.user, "summary": "x",
                            "start": start.isoformat(), "end": end.isoformat(), "all_day": False, "location": "", "description": "",
                            "transparent": transparent})

    def all_day(self, day: date, days: int = 1, *, calendar="Personal", transparent=False):
        self.events.append({"uid": f"ad-{len(self.events)}", "calendar": calendar, "owner": self.user, "summary": "x",
                            "start": day.isoformat(), "end": (day + timedelta(days=days)).isoformat(), "all_day": True,
                            "location": "", "description": "", "transparent": transparent})


def next_monday(min_days: int = 8) -> date:
    d = datetime.now(UTC).date() + timedelta(days=min_days)
    while d.weekday() != 0:
        d += timedelta(days=1)
    return d


def paris(day: date, hh: int, mm: int = 0) -> datetime:
    from zoneinfo import ZoneInfo
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=ZoneInfo("Europe/Paris")).astimezone(UTC)


async def setup_owner(owner: str = "erin", *, handle: str = "erin-demo", mode: str = "auto", sender: str = "", slug: str = "intro",
                      tz: str = "Europe/Paris", visibility: str = "public", **type_kw) -> Dict[str, Any]:
    """A profile, a schedule (Mon-Fri 09-12) and one type, straight through `manage` (no HTTP)."""
    from assist.booking import manage
    await manage.put_profile(owner, {"handle": handle, "display_name": "Erin Example", "enabled": True,
                                     "write_calendar": {"owner": owner, "name": "Bookings"}})
    sch = manage.put_schedule(owner, None, {"name": "Hours", "tz": tz,
                                            "weekly": {d: [["09:00", "12:00"]] for d in ("mon", "tue", "wed", "thu", "fri")}})
    data = {"title": "Intro call", "slug": slug, "duration_min": 30, "schedule_id": sch["id"], "confirm_mode": mode,
            "min_notice_min": 0, "horizon_days": 60, "visibility": visibility, "location_text": "Video call", **type_kw}
    if sender:
        data["sender_account"] = sender
    t = await manage.create_type(owner, data)
    return {"schedule": sch, "type": t}
