# SPDX-License-Identifier: MPL-2.0
"""An in-memory CalDAV server that answers like Nextcloud (sabre/dav) does.

Same prefixes and shapes as a real Nextcloud 34 multistatus (`d:`, `cal:`,
`cs:`, `oc:`, `nc:`, `x1:` for Apple's calendar-color), the same sharing
model (a calendar shared with bob appears in HIS home as
`<uri>_shared_by_<owner>`, `oc:invite` on the owner's copy) and the same
ETag/If-Match/If-None-Match rules. Recorded from the shapes of a real
server, with fictional users and data only. Used by tests/test_tasks_*.py.
"""
from __future__ import annotations

import base64
import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote
from xml.sax.saxutils import escape

import httpx

ROOT = "/remote.php/dav/calendars/"
NSDECL = ('xmlns:d="DAV:" xmlns:s="http://sabredav.org/ns" xmlns:cal="urn:ietf:params:xml:ns:caldav" '
          'xmlns:cs="http://calendarserver.org/ns/" xmlns:oc="http://owncloud.org/ns" '
          'xmlns:nc="http://nextcloud.com/ns"')


@dataclass
class Cal:
    owner: str
    uri: str
    name: str
    comps: Tuple[str, ...] = ("VTODO",)
    color: Optional[str] = None
    objects: Dict[str, Tuple[str, str]] = field(default_factory=dict)   # name -> (etag, ics)
    ctag: int = 1
    shares: Dict[str, bool] = field(default_factory=dict)              # user -> write
    changes: List[Tuple[int, str]] = field(default_factory=list)       # (sync token after, object name)
    forgot_before: int = 0             # sync tokens older than this are invalid (sabre: 403 valid-sync-token)
    cal_id: int = 0                    # Nextcloud's numeric calendar id (Activity's `calendar.id`)


class FakeCalDav:
    def __init__(self, users: Dict[str, str], host: str = "dav", *, plain: bool = False,
                 mkcalendar_only: bool = False):
        """`plain=True`: a standard CalDAV server that is not Nextcloud (Radicale, Baikal): the calendars
        live under `/dav/calendars/<user>/`, no `oc:`/`nc:` properties, no sharing, no OCS."""
        self.users = users
        self.host = host
        self.plain = plain
        self.mkcalendar_only = mkcalendar_only      # makes calendars with MKCALENDAR only (MKCOL: 403)
        self.root = "/dav/calendars/" if plain else ROOT
        self.cals: List[Cal] = []
        self.requests: List[Tuple[str, str]] = []
        self.display = {u: u.capitalize() for u in users}
        # Nextcloud's Activity app: user -> their stream (newest last)
        self.activity_enabled = True
        self.activity: Dict[str, List[dict]] = {u: [] for u in users}
        self._activity_id = 41000

    # ── setup helpers ───────────────────────────────────────────────────────
    def add_calendar(self, owner: str, uri: str, name: str, comps=("VTODO",), color=None) -> Cal:
        c = Cal(owner, uri, name, tuple(comps), color, cal_id=len(self.cals) + 1)
        self.cals.append(c)
        return c

    def put_object(self, cal: Cal, name: str, ics: str) -> str:
        etag = '"' + hashlib.md5(ics.encode()).hexdigest() + '"'
        cal.objects[name] = (etag, ics)
        cal.ctag += 1
        cal.changes.append((cal.ctag, name))
        return etag

    def delete_object(self, cal: Cal, name: str) -> None:
        del cal.objects[name]
        cal.ctag += 1
        cal.changes.append((cal.ctag, name))

    # ── what another CalDAV client (Tasks.org, Apple, the web app) does ────
    def client_write(self, actor: str, cal: Cal, name: str, ics: str, verb: str = "") -> str:
        """`actor` writes `name` as another app would (no ERI involved)."""
        old = cal.objects.get(name)
        etag = self.put_object(cal, name, ics)
        if not verb:
            verb = "created" if old is None else (
                "solved" if "STATUS:COMPLETED" in ics and "STATUS:COMPLETED" not in old[1] else "updated")
        self.log_activity(actor, cal, ics, verb)
        return etag

    def client_delete(self, actor: str, cal: Cal, name: str) -> None:
        ics = cal.objects[name][1]
        self.delete_object(cal, name)
        self.log_activity(actor, cal, ics, "deleted")

    def log_activity(self, actor: str, cal: Cal, ics: str, verb: str) -> None:
        """What Nextcloud's dav app publishes (type `calendar_todo`) to the
        owner and every sharee of the calendar, with the OCS v2 shape."""
        if not self.activity_enabled:
            return
        uid = (re.search(r"^UID:(.*?)\r?$", ics, re.M) or [None, ""])[1]
        title = (re.search(r"^SUMMARY:(.*?)\r?$", ics, re.M) or [None, ""])[1]
        self._activity_id += 1
        for who in [cal.owner, *cal.shares]:
            params = {"calendar": {"type": "calendar", "id": str(cal.cal_id), "name": cal.name},
                      "todo": {"type": "calendar-todo", "id": uid, "name": title}}
            if who == actor:
                subject = f"You {verb} to-do {{todo}} in list {{calendar}}"
            else:
                params["actor"] = {"type": "user", "id": actor, "name": self.display.get(actor, actor)}
                subject = f"{{actor}} {verb} to-do {{todo}} in list {{calendar}}"
            self.activity.setdefault(who, []).append({
                "activity_id": self._activity_id, "app": "dav", "type": "calendar_todo", "user": actor,
                "affecteduser": who, "subject": subject.replace("{todo}", title).replace("{calendar}", cal.name),
                "subject_rich": [subject, params], "object_type": "calendar", "object_id": cal.cal_id,
                "object_name": "", "datetime": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime())})

    def _activity_api(self, user: str, req: httpx.Request) -> httpx.Response:
        if not self.activity_enabled:
            return httpx.Response(404, json={"ocs": {"meta": {"status": "failure", "statuscode": 404}, "data": []}})
        q = req.url.params
        limit = int(q.get("limit", "50"))
        stream = self.activity.get(user, [])
        if q.get("sort") == "asc" and q.get("since"):
            page = [a for a in stream if a["activity_id"] > int(q["since"])][:limit]
        else:
            page = list(reversed(stream))[:limit]
        if not page:
            return httpx.Response(304)
        return httpx.Response(200, json={"ocs": {"meta": {"status": "ok", "statuscode": 200}, "data": page}},
                              headers={"X-Activity-Last-Given": str(page[-1]["activity_id"])})

    def cal(self, owner: str, uri: str) -> Cal:
        return next(c for c in self.cals if c.owner == owner and c.uri == uri)

    # ── resolution ──────────────────────────────────────────────────────────
    def _visible(self, user: str) -> List[Tuple[str, Cal]]:
        out = []
        for c in self.cals:
            if c.owner == user:
                out.append((c.uri, c))
            elif user in c.shares:
                out.append((f"{c.uri}_shared_by_{c.owner}", c))
        return out

    def _resolve(self, user: str, path: str) -> Tuple[Optional[Cal], Optional[str], bool]:
        """(calendar, object name or None, can_write) for a path in `user`'s home."""
        rest = path[len(self.root) + len(user) + 1:]
        parts = [unquote(p) for p in rest.split("/") if p]
        if not parts:
            return None, None, False
        for uri, c in self._visible(user):
            if uri == parts[0]:
                write = c.owner == user or c.shares.get(user, False)
                return c, (parts[1] if len(parts) > 1 else None), write
        return None, None, False

    # ── XML ─────────────────────────────────────────────────────────────────
    def _cal_response(self, user: str, uri: str, c: Cal) -> str:
        href = f"{self.root}{user}/{uri}/"
        comps = "".join(f'<cal:comp name="{x}"/>' for x in c.comps)
        write = c.owner == user or c.shares.get(user, False)
        privs = ("<d:privilege><d:read/></d:privilege>"
                 + ("<d:privilege><d:write/></d:privilege><d:privilege><d:write-content/></d:privilege>"
                    if write else ""))
        color = (f'<x1:calendar-color xmlns:x1="http://apple.com/ns/ical/">{c.color}</x1:calendar-color>'
                 if c.color else "")
        invite = ""
        if c.owner == user and c.shares:
            users = "".join(
                f"<oc:user><d:href>principal:principals/users/{u}</d:href>"
                f"<oc:common-name>{self.display.get(u, u)}</oc:common-name><oc:invite-accepted/>"
                f"<oc:access>{'<oc:read-write/>' if w else '<oc:read/>'}</oc:access></oc:user>"
                for u, w in c.shares.items())
            invite = f"<oc:invite>{users}</oc:invite>"
        nc_props = "" if self.plain else (
            f"<oc:owner-principal>principals/users/{c.owner}</oc:owner-principal>"
            f"<nc:owner-displayname>{self.display.get(c.owner, c.owner)}</nc:owner-displayname>{invite}")
        ok = (f"<d:displayname>{escape(c.name)}</d:displayname><cs:getctag>http://sabre.io/ns/sync/{c.ctag}"
              f"</cs:getctag><d:resourcetype><d:collection/><cal:calendar/>"
              f"{'<cs:shared/>' if c.owner != user else ''}</d:resourcetype>"
              f"<cal:supported-calendar-component-set>{comps}</cal:supported-calendar-component-set>"
              f"{color}<d:current-user-privilege-set>{privs}</d:current-user-privilege-set>"
              f"{nc_props}")
        missing = "" if c.color else '<x1:calendar-color xmlns:x1="http://apple.com/ns/ical/"/>'
        return (f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{ok}</d:prop>"
                f"<d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
                + (f"<d:propstat><d:prop>{missing}</d:prop><d:status>HTTP/1.1 404 Not Found</d:status>"
                   f"</d:propstat>" if missing else "")
                + "</d:response>")

    def _ms(self, inner: str) -> httpx.Response:
        return httpx.Response(207, content=f'<?xml version="1.0"?><d:multistatus {NSDECL}>{inner}'
                                           f'</d:multistatus>'.encode(),
                              headers={"content-type": "application/xml; charset=utf-8"})

    # ── handler ─────────────────────────────────────────────────────────────
    def _auth(self, req: httpx.Request) -> Optional[str]:
        h = req.headers.get("authorization", "")
        if not h.startswith("Basic "):
            return None
        user, _, pwd = base64.b64decode(h[6:]).decode().partition(":")
        return user if self.users.get(user) == pwd else None

    def httpx_handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.requests.append((req.method, path))
        user = self._auth(req)
        if user is None:
            return httpx.Response(401)
        if path == "/ocs/v2.php/apps/activity/api/v2/activity/calendar_todo":
            return httpx.Response(404) if self.plain else self._activity_api(user, req)
        home = f"{self.root}{user}/"
        if not path.startswith(home):
            return httpx.Response(403)
        body = req.content.decode() if req.content else ""
        m = req.method
        if m == "PROPFIND":
            if path.rstrip("/") == home.rstrip("/"):
                inner = (f"<d:response><d:href>{home}</d:href><d:propstat><d:prop><d:resourcetype>"
                         f"<d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status>"
                         f"</d:propstat></d:response>")
                if req.headers.get("depth") == "1":
                    inner += "".join(self._cal_response(user, uri, c) for uri, c in self._visible(user))
                    # what a real home also lists: not task lists
                    inner += (f"<d:response><d:href>{home}inbox/</d:href><d:propstat><d:prop>"
                              f"<d:resourcetype><d:collection/><cal:schedule-inbox/></d:resourcetype>"
                              f"</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
                              f"<d:response><d:href>{home}trashbin/</d:href><d:propstat><d:prop>"
                              f"<d:resourcetype><d:collection/><nc:trash-bin/></d:resourcetype></d:prop>"
                              f"<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
                return self._ms(inner)
            c, obj, _ = self._resolve(user, path)
            if c is None or obj:
                return httpx.Response(404)
            uri = next(u for u, cc in self._visible(user) if cc is c)
            return self._ms(self._cal_response(user, uri, c))
        if m == "REPORT":
            c, obj, _ = self._resolve(user, path)
            if c is None:
                return httpx.Response(404)
            base = path.rstrip("/")
            if "sync-collection" in body:
                tok = (re.search(r"<d:sync-token>(.*?)</d:sync-token>", body, re.S) or [None, ""])[1].strip()
                if tok:
                    mt = re.fullmatch(r"http://sabre\.io/ns/sync/(\d+)", tok)
                    if not mt or int(mt.group(1)) < c.forgot_before or int(mt.group(1)) > c.ctag:
                        return httpx.Response(403, content=b'<?xml version="1.0"?><d:error xmlns:d="DAV:">'
                                                           b'<d:valid-sync-token/></d:error>')
                    names = sorted({n for t, n in c.changes if t > int(mt.group(1))})
                else:
                    names = sorted(c.objects)
                inner = ""
                for name in names:
                    if name in c.objects:
                        inner += (f"<d:response><d:href>{base}/{name}</d:href><d:propstat><d:prop>"
                                  f"<d:getetag>{escape(c.objects[name][0])}</d:getetag></d:prop>"
                                  f"<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
                    elif tok:
                        inner += (f"<d:response><d:href>{base}/{name}</d:href>"
                                  f"<d:status>HTTP/1.1 404 Not Found</d:status></d:response>")
                return self._ms(inner + f"<d:sync-token>http://sabre.io/ns/sync/{c.ctag}</d:sync-token>")
            want = None
            if "calendar-multiget" in body:
                want = {unquote(h.rstrip("/").rsplit("/", 1)[-1])
                        for h in re.findall(r"<d:href>(.*?)</d:href>", body, re.S)}
            inner = ""
            for name, (etag, ics) in sorted(c.objects.items()):
                if want is not None and name not in want:
                    continue
                if "BEGIN:VTODO" not in ics:
                    continue
                inner += (f"<d:response><d:href>{path.rstrip('/')}/{name}</d:href><d:propstat><d:prop>"
                          f"<d:getetag>{escape(etag)}</d:getetag><cal:calendar-data>{escape(ics)}"
                          f"</cal:calendar-data></d:prop><d:status>HTTP/1.1 200 OK</d:status>"
                          f"</d:propstat></d:response>")
            return self._ms(inner)
        if m == "MKCOL" and self.mkcalendar_only:
            return httpx.Response(403)
        if m in ("MKCOL", "MKCALENDAR"):
            name = re.search(r"<d:displayname>(.*?)</d:displayname>", body, re.S)
            color = re.search(r"<ic:calendar-color>(.*?)</ic:calendar-color>", body)
            uri = path[len(home):].strip("/")
            if any(c.owner == user and c.uri == uri for c in self.cals):
                return httpx.Response(405)
            self.add_calendar(user, uri, name.group(1) if name else uri, ("VTODO",),
                              color.group(1) if color else None)
            return httpx.Response(201)
        if m == "PROPPATCH":
            c, obj, write = self._resolve(user, path)
            if c is None:
                return httpx.Response(404)
            if c.owner != user:
                return httpx.Response(403)
            name = re.search(r"<d:displayname>(.*?)</d:displayname>", body, re.S)
            color = re.search(r"<ic:calendar-color>(.*?)</ic:calendar-color>", body)
            if name:
                c.name = name.group(1)
            if color:
                c.color = color.group(1)
            return self._ms(f"<d:response><d:href>{path}</d:href></d:response>")
        if m == "POST" and self.plain:
            return httpx.Response(405)           # no sharing extension: a POST on a collection is refused
        if m == "POST":
            c, obj, _ = self._resolve(user, path)
            if c is None:
                return httpx.Response(404)
            if c.owner != user:
                return httpx.Response(403)
            for block, rw in re.findall(r"<oc:set>(.*?)(<oc:read-write/>)?</oc:set>", body, re.S):
                who = re.search(r"principals/users/([^<]+)</d:href>", block)
                if who:
                    if who.group(1) not in self.users:
                        return httpx.Response(400)
                    c.shares[who.group(1)] = bool(rw)
            for block in re.findall(r"<oc:remove>(.*?)</oc:remove>", body, re.S):
                who = re.search(r"principals/users/([^<]+)</d:href>", block)
                if who:
                    c.shares.pop(who.group(1), None)
            return httpx.Response(200)
        c, obj, write = self._resolve(user, path)
        if m == "DELETE" and c is not None and not obj:
            # a whole calendar: only its owner deletes it (Nextcloud: a sharee's
            # DELETE would only unsubscribe; ERI refuses that before getting here)
            if c.owner != user:
                return httpx.Response(403)
            self.cals.remove(c)
            return httpx.Response(204)
        if c is None or not obj:
            return httpx.Response(404)
        cur = c.objects.get(obj)
        if m == "GET":
            if cur is None:
                return httpx.Response(404)
            return httpx.Response(200, content=cur[1].encode(),
                                  headers={"etag": cur[0], "content-type": "text/calendar; charset=utf-8"})
        if m == "PUT":
            if not write:
                return httpx.Response(403)
            if req.headers.get("if-none-match") == "*" and cur is not None:
                return httpx.Response(412)
            im = req.headers.get("if-match")
            if im and (cur is None or im != cur[0]):
                return httpx.Response(412)
            etag = self.put_object(c, obj, body)
            self.log_activity(user, c, body, "created" if cur is None else "updated")
            return httpx.Response(204 if cur else 201, headers={"etag": etag})
        if m == "DELETE":
            if not write:
                return httpx.Response(403)
            if cur is None:
                return httpx.Response(404)
            im = req.headers.get("if-match")
            if im and im != cur[0]:
                return httpx.Response(412)
            self.delete_object(c, obj)
            self.log_activity(user, c, cur[1], "deleted")
            return httpx.Response(204)
        return httpx.Response(405)


# Two VTODOs as other clients write them (fictional content).
APPLE_REMINDER = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Apple Inc.//iOS 18.0//EN\r\nCALSCALE:GREGORIAN\r\n"
    "BEGIN:VTODO\r\nUID:6A9E0C2D-0B5A-4E7B-9A63-1F2E3D4C5B6A\r\nCREATED:20261001T080000Z\r\n"
    "DTSTAMP:20261001T080000Z\r\nLAST-MODIFIED:20261002T090000Z\r\nSUMMARY:Comprare il latte\r\n"
    "DESCRIPTION:intero\\, bio\\nalmeno 2 litri\r\nDUE;VALUE=DATE:20261015\r\nPRIORITY:1\r\n"
    "STATUS:NEEDS-ACTION\r\nX-APPLE-SORT-ORDER:731112345\r\n"
    "X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-TITLE=Supermercato:geo:45.07,7.68\r\n"
    "BEGIN:VALARM\r\nUID:ALARM-1\r\nACTION:DISPLAY\r\nDESCRIPTION:Reminder\r\n"
    "TRIGGER;VALUE=DATE-TIME:20261015T070000Z\r\nEND:VALARM\r\n"
    "BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER;X-APPLE-PROXIMITY=ARRIVE:\r\n"
    "X-APPLE-STRUCTURED-LOCATION;VALUE=URI:geo:45.07,7.68\r\nEND:VALARM\r\n"
    "END:VTODO\r\nEND:VCALENDAR\r\n")

TASKS_ORG_SUBTASK = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:+//IDN tasks.org//android-140000//EN\r\n"
    "BEGIN:VTODO\r\nDTSTAMP:20261003T101010Z\r\nUID:3456789012345678901\r\n"
    "CREATED:20261003T101000Z\r\nLAST-MODIFIED:20261003T101010Z\r\nSUMMARY:Scegliere il colore\r\n"
    "PRIORITY:5\r\nCATEGORIES:casa,lavori\r\nRELATED-TO;RELTYPE=PARENT:1234567890123456789\r\n"
    "DUE;TZID=Europe/Rome:20261020T180000\r\nDTSTART;TZID=Europe/Rome:20261020T180000\r\n"
    "RRULE:FREQ=WEEKLY;BYDAY=TU,FR\r\nX-TASKS-ORG-ORDER:3\r\n"
    "BEGIN:VALARM\r\nTRIGGER;RELATED=END:-PT15M\r\nACTION:DISPLAY\r\nDESCRIPTION:Default Tasks.org description\r\n"
    "END:VALARM\r\nEND:VTODO\r\nEND:VCALENDAR\r\n")
