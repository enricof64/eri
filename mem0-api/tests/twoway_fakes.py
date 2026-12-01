# SPDX-License-Identifier: AGPL-3.0-only
"""Fakes for the two-way Google sync tests: a Google Calendar API with ETags, sync tokens,
extendedProperties, access roles and per-event ownership, and a CalDAV that behaves like
Nextcloud in the one way that matters here: it RE-SERIALISES every ICS it stores, so a byte
comparison would see a change in every event."""
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

import httpx

from mem0api import google_api as gapi
from mem0api import google_dav as gdav

ACCESS = "ya29.access-secret"
RT = "1//refresh-secret-token-ZZZ"
T0 = datetime(2026, 11, 17, 10, 0, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self):
        self.t = T0.timestamp()

    def __call__(self):
        return self.t

    def tick(self, s=60):
        self.t += s
        return self.t

    def iso(self):
        return datetime.fromtimestamp(self.t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class GCal:
    """One Google calendar: current events + a change log for sync tokens."""

    def __init__(self, g, gid, role="owner", tz="Europe/Rome", owner="me@example.org", page=50):
        self.g, self.gid, self.role, self.tz, self.owner, self.page = g, gid, role, tz, owner, page
        self.events, self.log = {}, []
        self.fail = None                                   # (status, reason) once, on writes

    def _stamp(self, ev):
        self.g.n += 1
        ev["etag"] = f'"{self.g.n}"'
        ev["updated"] = self.g.clock.iso()
        self.events[ev["id"]] = ev
        self.log.append(json.loads(json.dumps(ev)))
        return ev

    def put(self, ev, mine=True):
        """Seed or change an event the way Google would (someone else's change)."""
        ev = dict(ev)
        ev.setdefault("iCalUID", f"{ev['id']}@google.com")
        ev.setdefault("status", "confirmed")
        ev.setdefault("htmlLink", f"https://calendar.example/{ev['id']}")
        if mine:
            ev.setdefault("organizer", {"email": self.owner, "self": True})
            ev.setdefault("creator", {"email": self.owner, "self": True})
        return self._stamp(ev)

    def remove(self, eid):
        old = self.events.pop(eid, None)
        tomb = {"id": eid, "status": "cancelled"}
        if old and old.get("recurringEventId"):
            tomb.update(recurringEventId=old["recurringEventId"], originalStartTime=old.get("originalStartTime"))
        self.log.append(tomb)
        for k in [k for k, v in self.events.items() if v.get("recurringEventId") == eid]:
            self.remove(k)


class FakeGoogle:
    def __init__(self, clock):
        self.clock, self.n = clock, 0
        self.cals, self.writes, self.calls, self.write_cals = {}, [], [], []
        self.refresh_error = None
        self.rate_writes = 0                               # answer 429 to this many writes

    def cal(self, gid, **kw):
        self.cals[gid] = GCal(self, gid, **kw)
        return self.cals[gid]

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler))

    # -- http --
    def handler(self, req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if url.startswith(gapi.TOKEN_URL):
            if self.refresh_error:
                return httpx.Response(400, json={"error": self.refresh_error})
            return httpx.Response(200, json={"access_token": ACCESS, "expires_in": 3500})
        m = re.match(r".*/calendar/v3/calendars/([^/]+)(?:/events(?:/([^/?]+))?)?$", req.url.path)
        assert m, url
        cal = self.cals[unquote(m.group(1))]
        eid = unquote(m.group(2)) if m.group(2) else ""
        is_events = "/events" in req.url.path
        if not is_events:
            return httpx.Response(200, json={"id": cal.gid, "timeZone": cal.tz})
        if req.method == "GET":
            return self._list(cal, dict(req.url.params))
        assert req.url.params.get("sendUpdates") == "none", "a write must never notify attendees"
        self.writes.append((req.method, eid))
        self.write_cals.append(cal.gid)
        if self.rate_writes:
            self.rate_writes -= 1
            return httpx.Response(429, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}},
                                  headers={"Retry-After": "1"})
        if cal.fail:
            st, reason = cal.fail
            cal.fail = None
            return httpx.Response(st, json={"error": {"errors": [{"reason": reason}]}})
        body = json.loads(req.content) if req.content else {}
        if req.method == "POST":
            return self._insert(cal, body)
        ev = cal.events.get(eid)
        if req.method == "PATCH" and ev is None and "_" in eid and eid.split("_")[0] in cal.events:
            ev = self._instance(cal, eid)
        if ev is None:
            return httpx.Response(404, json={"error": {"errors": [{"reason": "notFound"}]}})
        if cal.role not in ("owner", "writer"):
            return httpx.Response(403, json={"error": {"errors": [{"reason": "requiredAccessLevel"}]}})
        mine = (ev.get("organizer") or {}).get("self") or ev.get("guestsCanModify")
        if not mine:
            return httpx.Response(403, json={"error": {"errors": [{"reason": "forbiddenForNonOrganizer"}]}})
        want = req.headers.get("If-Match")
        if want and want != ev["etag"]:
            return httpx.Response(412, json={"error": {"errors": [{"reason": "conditionNotMet"}]}})
        if req.method == "DELETE":
            cal.remove(eid)
            return httpx.Response(204)
        for k, v in body.items():
            if k == "extendedProperties":
                ev.setdefault("extendedProperties", {}).setdefault("private", {}).update(v.get("private") or {})
            else:
                ev[k] = v
        return httpx.Response(200, json=cal._stamp(ev))

    def _instance(self, cal, iid):
        mid, suffix = iid.split("_", 1)
        master = cal.events[mid]
        dt = datetime.strptime(suffix, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        ev = {"id": iid, "recurringEventId": mid, "status": "confirmed", "iCalUID": master["iCalUID"],
              "originalStartTime": {"dateTime": dt.isoformat().replace("+00:00", "Z")},
              "organizer": master.get("organizer"), "creator": master.get("creator"),
              "start": master["start"], "end": master["end"], "summary": master.get("summary")}
        cal.events[iid] = ev
        return ev

    def _insert(self, cal, body):
        if cal.role not in ("owner", "writer"):
            return httpx.Response(403, json={"error": {"errors": [{"reason": "requiredAccessLevel"}]}})
        if body["id"] in cal.events:
            return httpx.Response(409, json={"error": {"errors": [{"reason": "duplicate"}]}})
        ev = dict(body, iCalUID=f"{body['id']}@google.com", status=body.get("status", "confirmed"),
                  organizer={"email": cal.owner, "self": True}, creator={"email": cal.owner, "self": True},
                  htmlLink=f"https://calendar.example/{body['id']}")
        return httpx.Response(200, json=cal._stamp(ev))

    def _list(self, cal, q):
        self.calls.append((cal.gid, q))
        tok = q.get("syncToken")
        source = cal.log[int(tok[2:]):] if tok else [e for e in cal.events.values()]
        start = int(q.get("pageToken") or 0)
        body = {"items": source[start:start + cal.page]}
        if start + cal.page < len(source):
            body["nextPageToken"] = str(start + cal.page)
        else:
            body["nextSyncToken"] = f"st{len(cal.log)}"
        return httpx.Response(200, json=body)


# ── Nextcloud-like CalDAV ────────────────────────────────────────────────────

def normalise(text: str) -> str:
    """What Sabre/Nextcloud does on the way in or out: other line endings and folding, other
    property order, extra X- properties, CREATED/LAST-MODIFIED rewritten, DTSTAMP changed."""
    from icalendar import Calendar
    cal = Calendar.from_ical(text)
    cal.add("x-wr-calname", "normalised")
    for c in cal.walk("VEVENT"):
        c.pop("dtstamp", None)
        c.add("dtstamp", datetime(2030, 1, 1, tzinfo=timezone.utc))
        c.pop("last-modified", None)
        c.add("created", datetime(2020, 1, 1, tzinfo=timezone.utc))
        c.add("x-nextcloud-touched", "1")
        c.pop("sequence", None)
        c.add("sequence", 0)
        for k in sorted(c.keys(), reverse=True):               # a different property order
            v = c.pop(k)
            c[k] = v
    return cal.to_ical().decode().replace("\r\n", "\n")


class FakeNC:
    """CalDAV for several people. Objects: {fn: {"text", "etag", "lm"}}."""

    def __init__(self, clock):
        self.clock, self.cal, self.n = clock, {}, 0
        self.puts, self.deletes = [], []
        self.fail_put = 0

    def _bump(self, obj):
        self.n += 1
        obj["etag"] = f"e{self.n}"
        obj["lm"] = self.clock.t

    def user_put(self, user, slug, fn, ics):
        """The person (or ERI Agenda) writes an object straight into the calendar."""
        c = self.cal[(user, slug)]
        obj = c["objs"].setdefault(fn, {})
        obj["text"] = ics
        self._bump(obj)

    def touch(self, user, slug):
        """Nextcloud re-serialises everything (an upgrade, a re-index): new bytes, new ETags, same events."""
        for obj in self.cal[(user, slug)]["objs"].values():
            obj["text"] = normalise(obj["text"])
            self._bump(obj)

    def dav(self, user):
        nc = self

        class D:
            async def aclose(self_): ...

            def _c(self_, slug):
                if not gdav.SLUG_RX.match(slug):
                    raise gdav.DavError("dav.bad_slug")
                return nc.cal.get((user, slug))

            async def exists(self_, slug):
                return self_._c(slug) is not None

            async def create(self_, slug, name):
                nc.cal[(user, slug)] = {"name": name, "objs": {}}

            async def rename(self_, slug, name):
                self_._c(slug)["name"] = name

            async def put(self_, slug, fn, ics, if_match="", create_only=False):
                c = self_._c(slug)
                if c is None:
                    raise gdav.DavError("dav.calendar_missing", 404)
                if nc.fail_put:
                    nc.fail_put -= 1
                    raise gdav.DavError("dav.put", 500)
                cur = c["objs"].get(fn)
                if if_match and (cur is None or cur["etag"] != if_match.strip('"')):
                    raise gdav.DavError("dav.conflict", 412)
                if create_only and cur is not None:
                    raise gdav.DavError("dav.conflict", 412)
                obj = c["objs"].setdefault(fn, {})
                obj["text"] = normalise(ics)
                nc._bump(obj)
                nc.puts.append((user, slug, fn))
                return ""                                       # like Nextcloud: often no ETag on PUT

            async def get(self_, slug, fn):
                c = self_._c(slug)
                o = c["objs"].get(fn) if c else None
                if o is None:
                    raise gdav.DavError("dav.not_found", 404)
                return o["text"], o["etag"]

            async def delete(self_, slug, fn="", if_match=""):
                c = self_._c(slug)
                if fn:
                    cur = c["objs"].get(fn)
                    if if_match and cur and cur["etag"] != if_match.strip('"'):
                        raise gdav.DavError("dav.conflict", 412)
                    c["objs"].pop(fn, None)
                else:
                    nc.cal.pop((user, slug), None)
                nc.deletes.append((user, slug, fn))

            async def listing(self_, slug):
                c = self_._c(slug)
                if c is None:
                    raise gdav.DavError("dav.calendar_missing", 404)
                return {fn: (o["etag"], o["lm"]) for fn, o in c["objs"].items()}

            async def etags(self_, slug):
                return {fn: et for fn, (et, _l) in (await self_.listing(slug)).items()}
        return D()
