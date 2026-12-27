# SPDX-License-Identifier: MPL-2.0
"""CalDAV adapter: tasks as VTODO in the person's calendars (primary backend).

Verified against Nextcloud (sabre/dav); standard CalDAV elsewhere (Radicale,
Baïkal, iCloud). What only Nextcloud has (shared lists = `oc:share`, who changed
a to-do = OCS Activity) are CAPABILITY FLAGS of the instance (`capabilities.sharing`,
`.attribution`), decided per server in `discover()`: a server without them gets
`false` and every route and tool says so instead of failing (SPEC §989).

- A list is a calendar collection that accepts VTODO. Its id is the base64url
  of the collection href exactly as the server wrote it (see
  `brain_core.connectors.caldav.parse_collections`: re-encoding a name can
  turn an existing collection into a 404). Ids are checked to stay under the
  person's own calendar home — calendars shared WITH them live there too.
- A task's id is the resource name inside the list, as on the wire
  (`<uid>.ics` for ours, anything for other clients').
- Change detection: `getctag` per list (one PROPFIND for all lists); the app
  re-reads a list only when its ctag moved.
- Optimistic writes: If-Match with the resource ETag; 412 → `ConflictError`
  carrying the server's current task.
- Every write ERI makes (PUT / DELETE) is noted with its resulting ETag
  (`external.note_eri_write`), so the shared-list watcher (§36.9.1) never
  mistakes ERI's own changes for another app's.
- `sync_collection` (RFC 6578, WebDAV sync) and `multiget` are what the
  watcher uses: an incremental diff per list, then only the changed objects.
- `activities` reads Nextcloud's Activity app (OCS) for who changed a to-do.
"""
from __future__ import annotations

import base64
import hashlib
import re
import uuid
import xml.etree.ElementTree as ET
import json
import logging
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import escape as xml_escape
from zoneinfo import ZoneInfo

import httpx

from brain_core import dav, netguard

from .. import http
from ..errors import ApiError
from . import ical, vtodo
from .backend import SHARING_UNSUPPORTED, Capabilities, ConflictError, Share
from .registry import BuildCtx, StoreSpec
from .model import Task, TaskList, apply_changes

NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav", "cs": "http://calendarserver.org/ns/",
      "ic": "http://apple.com/ns/ical/", "oc": "http://owncloud.org/ns", "nc": "http://nextcloud.com/ns"}
log = logging.getLogger("brain-assist.tasks.caldav")
TIMEOUT_S = 20.0
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9._~%@+=,-]{1,255}$")
_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")

_PROPFIND_LISTS = (
    '<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" '
    'xmlns:cs="http://calendarserver.org/ns/" xmlns:ic="http://apple.com/ns/ical/" '
    'xmlns:oc="http://owncloud.org/ns" xmlns:nc="http://nextcloud.com/ns"><d:prop>'
    '<d:resourcetype/><d:displayname/><cs:getctag/><c:supported-calendar-component-set/>'
    '<ic:calendar-color/><d:current-user-privilege-set/><oc:owner-principal/>'
    '<nc:owner-displayname/><oc:invite/></d:prop></d:propfind>')

_REPORT_TODOS = (
    '<?xml version="1.0"?><c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    '<d:prop><d:getetag/><c:calendar-data/></d:prop><c:filter><c:comp-filter name="VCALENDAR">'
    '<c:comp-filter name="VTODO"/></c:comp-filter></c:filter></c:calendar-query>')


_SYNC_COLLECTION = (
    '<?xml version="1.0"?><d:sync-collection xmlns:d="DAV:"><d:sync-token>{token}</d:sync-token>'
    '<d:sync-level>1</d:sync-level><d:prop><d:getetag/></d:prop></d:sync-collection>')

_MULTIGET = (
    '<?xml version="1.0"?><c:calendar-multiget xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
    '<d:prop><d:getetag/><c:calendar-data/></d:prop>{hrefs}</c:calendar-multiget>')


class SyncTokenInvalid(Exception):
    """The server no longer knows the sync token: start again from scratch."""


def _eri_wrote(task_id: str, etag: Optional[str], done: Optional[bool] = None) -> None:
    """Note one of ERI's own writes (never fails the write)."""
    try:
        from . import external
        external.note_eri_write(task_id, etag, done)
    except Exception:  # noqa: BLE001
        log.exception("noting ERI's write of %s", task_id)


def _q(tag: str) -> str:
    p, local = tag.split(":")
    return f"{{{NS[p]}}}{local}"


def list_id_of(href: str) -> str:
    return base64.urlsafe_b64encode(href.encode()).decode().rstrip("=")


def list_key(origin: str, owner: str, base_uri: str) -> str:
    """The same shared list seen from every member's home: Nextcloud names a
    sharee's copy `<uri>_shared_by_<owner>`, so (server, owner, uri) is the
    identity. Hashed: the key travels to the app and into the stores."""
    return hashlib.sha1(f"{origin}|{owner}|{base_uri}".encode()).hexdigest()[:16]


def href_of(list_id: str) -> str:
    try:
        pad = "=" * (-len(list_id) % 4)
        return base64.urlsafe_b64decode(list_id + pad).decode()
    except (ValueError, UnicodeDecodeError):
        raise ApiError(404, "tasks.not_found", "list not found")


def _norm_etag(e: Optional[str]) -> str:
    e = (e or "").strip()
    if e.startswith("W/"):
        e = e[2:]
    return e.strip('"')


def _quoted(e: str) -> str:
    e = e.strip()
    return e if e.startswith('"') or e.startswith("W/") else f'"{e}"'


FLAVORS = ("", "auto", "nextcloud", "generic")


def nextcloud_capabilities(home_path: str, flavor: str = "") -> Dict[str, bool]:
    """What this server has that only Nextcloud (sabre/dav + its apps) has.

    One rule for every service (`brain_core.dav.nextcloud_features`); the CI check against a real
    Radicale asserts it too."""
    return dav.nextcloud_features(home_path, flavor)


class CalDavBackend:
    name = "caldav"
    capabilities = Capabilities(sharing=True, attribution=True)     # until `discover()` knows the server

    def __init__(self, url: str, user: str, password: str, tz: ZoneInfo, flavor: str = ""):
        u = (url or "").rstrip("/")
        self.flavor = (flavor or "").strip().lower()
        flavor_generic = self.flavor == "generic"
        # an explicit DAV path is used as is; otherwise the Nextcloud layout.
        # Only the PATH is looked at: a host called `dav` is not a DAV path.
        explicit = "/dav/" in f"{urlsplit(u).path}/" or flavor_generic
        self._typed_url, self._password = u, password
        self._set_home(f"{u}/" if explicit else f"{u}/remote.php/dav/calendars/{quote(user)}/")
        self.user = user
        self._auth = httpx.BasicAuth(user, password)
        self.tz = tz

    def _set_home(self, home: str) -> None:
        self.home = home
        sp = urlsplit(home)
        self.origin = f"{sp.scheme}://{sp.netloc}"
        self.home_path = sp.path
        self.capabilities = Capabilities(**nextcloud_capabilities(self.home_path, self.flavor))

    async def discover(self) -> "CalDavBackend":
        """RFC 6764 discovery (SPEC §784.2c): ask the server where the calendars are
        instead of assuming Nextcloud for every URL without `/dav/`. An explicit `/dav/`
        URL is used as typed; when the server does not answer discovery the legacy
        Nextcloud layout stays, so nothing that worked stops working. Call once, right
        after building the backend (the resolver does)."""
        found = await dav.aensure("caldav", self._typed_url, self.user, self._password)
        if found and found.home:
            self._set_home(found.home)
        return self

    # ── transport ───────────────────────────────────────────────────────────
    async def _req(self, method: str, url: str, *, body: Optional[str] = None,
                   headers: Optional[Dict[str, str]] = None) -> httpx.Response:
        h = dict(headers or {})
        if body is not None and "Content-Type" not in h:
            h["Content-Type"] = "application/xml; charset=utf-8"
        h.update(self._sign(method, url))
        try:
            await netguard.guard(url, "caldav")
        except netguard.BlockedURL as e:
            raise ApiError(502, "tasks.provider_error", f"task server address refused ({e})")
        try:
            r = await http.client().request(method, url, auth=self._auth, headers=h,
                                            content=body.encode() if body is not None else None,
                                            timeout=TIMEOUT_S)
        except httpx.TimeoutException:
            raise ApiError(504, "tasks.timeout", "the task server did not answer in time")
        except httpx.HTTPError as e:
            raise ApiError(502, "tasks.provider_error", f"task server unreachable ({type(e).__name__})")
        if r.status_code == 401:
            raise self._unauthorized()
        return r

    @staticmethod
    def _unauthorized() -> ApiError:
        return ApiError(502, "tasks.provider_error", "the task server refused the credentials")

    def _sign(self, method: str, url: str) -> Dict[str, str]:
        """Extra headers of one request (none: the account is authenticated by `self._auth`). `pimstore` signs here."""
        return {}

    def _url(self, href: str) -> str:
        return href if href.startswith(("http://", "https://")) else f"{self.origin}{href}"

    def _list_href(self, list_id: str) -> str:
        href = href_of(list_id)
        path = urlsplit(href).path or href
        if not path.startswith(self.home_path) or path.rstrip("/") == self.home_path.rstrip("/") \
                or ".." in path.split("/"):
            raise ApiError(404, "tasks.not_found", "list not found")
        return href if href.endswith("/") else href + "/"

    def _task_url(self, list_id: str, task_id: str) -> str:
        if not _TASK_ID_RE.match(task_id or "") or task_id in (".", ".."):
            raise ApiError(404, "tasks.not_found", "task not found")
        return self._url(self._list_href(list_id) + task_id)

    @staticmethod
    def _multistatus(r: httpx.Response) -> List[ET.Element]:
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise ApiError(502, "tasks.provider_error", "unreadable answer from the task server")
        return root.findall(_q("d:response"))

    @staticmethod
    def _ok_prop(resp: ET.Element) -> ET.Element:
        """The `prop` of the 200 propstat (404 propstats list what is missing)."""
        merged = ET.Element("prop")
        for ps in resp.findall(_q("d:propstat")):
            st = (ps.findtext(_q("d:status")) or "")
            if " 200 " in f"{st} ":
                p = ps.find(_q("d:prop"))
                if p is not None:
                    merged.extend(list(p))
        return merged

    # ── lists ───────────────────────────────────────────────────────────────
    def _to_list(self, resp: ET.Element) -> Optional[TaskList]:
        href = (resp.findtext(_q("d:href")) or "").strip()
        prop = self._ok_prop(resp)
        rt = prop.find(_q("d:resourcetype"))
        if not href or rt is None or rt.find(_q("c:calendar")) is None:
            return None
        comps = prop.find(_q("c:supported-calendar-component-set"))
        if comps is not None and len(comps):
            names = {(c.get("name") or "").upper() for c in comps.findall(_q("c:comp"))}
            if "VTODO" not in names:
                return None
        privs = prop.find(_q("d:current-user-privilege-set"))
        readonly = False
        if privs is not None and len(privs):
            granted = {child.tag for p in privs.findall(_q("d:privilege")) for child in p}
            readonly = not ({_q("d:write"), _q("d:write-content"), _q("d:all")} & granted)
        owner_p = (prop.findtext(f"{_q('oc:owner-principal')}") or "").strip().rstrip("/")
        shared_in = bool(owner_p) and owner_p.rsplit("/", 1)[-1] != self.user
        invite = prop.find(_q("oc:invite"))
        shared_out = invite is not None and invite.find(_q("oc:user")) is not None and not shared_in
        color = (prop.findtext(_q("ic:calendar-color")) or "").strip() or None
        if color and len(color) == 9:
            color = color[:7]                           # #RRGGBBAA → #RRGGBB
        owner = owner_p.rsplit("/", 1)[-1] if owner_p else self.user
        base = href.rstrip("/").rsplit("/", 1)[-1]
        if shared_in and base.endswith(f"_shared_by_{owner}"):
            base = base[: -len(f"_shared_by_{owner}")]
        return TaskList(
            id=list_id_of(href), name=(prop.findtext(_q("d:displayname")) or "").strip()
            or href.rstrip("/").rsplit("/", 1)[-1],
            color=color, ctag=(prop.findtext(_q("cs:getctag")) or "").strip() or None,
            readonly=readonly, shared=shared_in,
            owner=((prop.findtext(_q("nc:owner-displayname")) or "").strip() or None) if shared_in else None,
            shared_out=shared_out, key=list_key(self.origin, owner, base),
            owner_principal=owner, base_uri=base)

    def list_id_for(self, base_uri: str) -> str:
        """Id, in THIS account, of the collection `base_uri` of its own home."""
        return list_id_of(f"{self.home_path}{base_uri}/")

    async def lists(self) -> List[TaskList]:
        r = await self._req("PROPFIND", self.home, body=_PROPFIND_LISTS, headers={"Depth": "1"})
        if r.status_code == 404:
            raise ApiError(502, "tasks.provider_error", "no calendar home for this account")
        if r.status_code != 207:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        out = []
        for resp in self._multistatus(r):
            tl = self._to_list(resp)
            if tl is not None:
                out.append(tl)
        out.sort(key=lambda t: (t.shared, t.name.casefold()))
        return out

    async def _one_list(self, href: str) -> TaskList:
        r = await self._req("PROPFIND", self._url(href), body=_PROPFIND_LISTS, headers={"Depth": "0"})
        if r.status_code == 404:
            raise ApiError(404, "tasks.not_found", "list not found")
        if r.status_code != 207:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        for resp in self._multistatus(r):
            tl = self._to_list(resp)
            if tl is not None:
                return tl
        raise ApiError(404, "tasks.not_found", "list not found")

    async def create_list(self, name: str, color: Optional[str] = None) -> TaskList:
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "tasks"
        href = f"{self.home_path}{slug}-{uuid.uuid4().hex[:8]}/"
        color_xml = (f"<ic:calendar-color>{color}</ic:calendar-color>"
                     if color and _COLOR_RE.match(color) else "")
        comps = '<c:supported-calendar-component-set><c:comp name="VTODO"/></c:supported-calendar-component-set>'
        props = f"<d:displayname>{xml_escape(name)}</d:displayname>{color_xml}{comps}"
        ns = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:ic="http://apple.com/ns/ical/"'
        body = (f'<?xml version="1.0"?><d:mkcol {ns}><d:set><d:prop><d:resourcetype><d:collection/>'
                f'<c:calendar/></d:resourcetype>{props}</d:prop></d:set></d:mkcol>')
        r = await self._req("MKCOL", self._url(href), body=body)
        if r.status_code in (403, 405, 501) and self.flavor == "generic":
            # a server that makes calendars only with MKCALENDAR (RFC 4791), such as ERI's own PIM
            mk = f'<?xml version="1.0"?><c:mkcalendar {ns}><d:set><d:prop>{props}</d:prop></d:set></c:mkcalendar>'
            r = await self._req("MKCALENDAR", self._url(href), body=mk)
        if r.status_code not in (200, 201):
            raise ApiError(502, "tasks.provider_error", f"could not create the list (HTTP {r.status_code})")
        return await self._one_list(href)

    async def update_list(self, list_id: str, *, name: Optional[str] = None,
                          color: Optional[str] = None) -> TaskList:
        href = self._list_href(list_id)
        props = ""
        if name:
            props += f"<d:displayname>{xml_escape(name)}</d:displayname>"
        if color and _COLOR_RE.match(color):
            props += f"<ic:calendar-color>{color}</ic:calendar-color>"
        if props:
            body = ('<?xml version="1.0"?><d:propertyupdate xmlns:d="DAV:" '
                    'xmlns:ic="http://apple.com/ns/ical/"><d:set><d:prop>'
                    f'{props}</d:prop></d:set></d:propertyupdate>')
            r = await self._req("PROPPATCH", self._url(href), body=body)
            if r.status_code == 403:
                raise ApiError(403, "tasks.read_only", "this list cannot be changed")
            if r.status_code not in (200, 207):
                raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        return await self._one_list(href)

    async def delete_list(self, list_id: str) -> None:
        """Deletes the calendar (and its tasks). The caller checks ownership
        first: on Nextcloud a sharee's DELETE would only unsubscribe."""
        href = self._list_href(list_id)
        r = await self._req("DELETE", self._url(href))
        if r.status_code == 404:
            raise ApiError(404, "tasks.not_found", "list not found")
        if r.status_code == 403:
            raise ApiError(403, "tasks.read_only", "this list cannot be deleted")
        if r.status_code not in (200, 204):
            raise ApiError(502, "tasks.provider_error", f"could not delete the list (HTTP {r.status_code})")

    # ── tasks ───────────────────────────────────────────────────────────────
    def _parse_task(self, list_id: str, task_id: str, text: str, etag: Optional[str]) -> Optional[Task]:
        return vtodo.to_task(ical.parse(text), list_id=list_id, task_id=task_id, etag=etag, tz=self.tz)

    async def tasks(self, list_id: str) -> List[Task]:
        href = self._list_href(list_id)
        r = await self._req("REPORT", self._url(href), body=_REPORT_TODOS, headers={"Depth": "1"})
        if r.status_code == 404:
            raise ApiError(404, "tasks.not_found", "list not found")
        if r.status_code != 207:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        out: List[Task] = []
        for resp in self._multistatus(r):
            h = (resp.findtext(_q("d:href")) or "").strip()
            prop = self._ok_prop(resp)
            data = prop.findtext(_q("c:calendar-data"))
            if not h or not data:
                continue
            t = self._parse_task(list_id, h.rstrip("/").rsplit("/", 1)[-1], data,
                                 (prop.findtext(_q("d:getetag")) or "").strip() or None)
            if t is not None:
                out.append(t)
        return out

    async def _raw(self, list_id: str, task_id: str) -> Tuple[ical.Component, str]:
        r = await self._req("GET", self._task_url(list_id, task_id))
        if r.status_code == 404:
            raise ApiError(404, "tasks.not_found", "task not found")
        if r.status_code != 200:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        return ical.parse(r.text), r.headers.get("etag", "")

    async def get(self, list_id: str, task_id: str) -> Task:
        cal, etag = await self._raw(list_id, task_id)
        t = vtodo.to_task(cal, list_id=list_id, task_id=task_id, etag=etag or None, tz=self.tz)
        if t is None:
            raise ApiError(404, "tasks.not_found", "task not found")
        return t

    async def _current_or_none(self, list_id: str, task_id: str) -> Optional[Task]:
        try:
            return await self.get(list_id, task_id)
        except ApiError:
            return None

    async def _put(self, url: str, cal: ical.Component, headers: Dict[str, str]) -> httpx.Response:
        return await self._req("PUT", url, body=ical.serialize(cal),
                               headers={**headers, "Content-Type": "text/calendar; charset=utf-8"})

    async def create(self, list_id: str, task: Task) -> Task:
        cal, uid = vtodo.new_calendar(task.uid or None)
        task.uid = uid
        vtodo.apply(cal, task, self.tz)
        task_id = f"{quote(uid, safe='')}.ics" if _TASK_ID_RE.match(f"{uid}.ics") is None else f"{uid}.ics"
        r = await self._put(self._task_url(list_id, task_id), cal, {"If-None-Match": "*"})
        if r.status_code == 412:
            # already there: a create retried after a lost answer → the same task
            existing = await self._current_or_none(list_id, task_id)
            if existing is not None and existing.uid == uid:
                return existing
            raise ApiError(409, "tasks.exists", "a task with this uid already exists")
        if r.status_code == 403:
            raise ApiError(403, "tasks.read_only", "this list is read-only")
        if r.status_code not in (200, 201, 204):
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        etag = r.headers.get("etag")
        if etag:
            created = vtodo.to_task(cal, list_id=list_id, task_id=task_id, etag=etag, tz=self.tz)
            if created is not None:
                _eri_wrote(task_id, etag, created.done)
                return created
        made = await self.get(list_id, task_id)
        _eri_wrote(task_id, made.etag, made.done)
        return made

    async def update(self, list_id: str, task_id: str, changes: Dict[str, Any],
                     if_match: Optional[str] = None) -> Task:
        cal, etag = await self._raw(list_id, task_id)
        cur = vtodo.to_task(cal, list_id=list_id, task_id=task_id, etag=etag or None, tz=self.tz)
        if cur is None:
            raise ApiError(404, "tasks.not_found", "task not found")
        if if_match and _norm_etag(if_match) != _norm_etag(etag):
            raise ConflictError(cur)
        new = apply_changes(cur, changes)
        fields = set(changes)
        if "done" in fields:
            fields.add("done")
        vtodo.apply(cal, new, self.tz, fields=fields)
        r = await self._put(self._task_url(list_id, task_id), cal,
                            {"If-Match": _quoted(etag)} if etag else {})
        if r.status_code == 412:
            raise ConflictError(await self._current_or_none(list_id, task_id))
        if r.status_code == 403:
            raise ApiError(403, "tasks.read_only", "this task is read-only")
        if r.status_code == 404:
            raise ApiError(404, "tasks.not_found", "task not found")
        if r.status_code not in (200, 201, 204):
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        new_etag = r.headers.get("etag")
        if new_etag:
            out = vtodo.to_task(cal, list_id=list_id, task_id=task_id, etag=new_etag, tz=self.tz)
            if out is not None:
                _eri_wrote(task_id, new_etag, out.done)
                return out
        got = await self.get(list_id, task_id)
        _eri_wrote(task_id, got.etag, got.done)
        return got

    async def delete(self, list_id: str, task_id: str, if_match: Optional[str] = None) -> None:
        url = self._task_url(list_id, task_id)
        r = await self._req("DELETE", url, headers={"If-Match": _quoted(if_match)} if if_match else {})
        if r.status_code == 412:
            raise ConflictError(await self._current_or_none(list_id, task_id))
        if r.status_code == 403:
            raise ApiError(403, "tasks.read_only", "this task is read-only")
        if r.status_code in (200, 204, 404):
            _eri_wrote(task_id, None)
            return
        raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")

    # ── change detection for the shared-list watcher (§36.9.1) ──────────────
    async def sync_collection(self, list_id: str, token: str = "") -> Tuple[str, Dict[str, str], Set[str]]:
        """RFC 6578 sync of one list: `(new_token, {name: etag} changed or new,
        {name} deleted)`. With an empty token: every object (nothing deleted).
        `SyncTokenInvalid` when the server forgot `token`."""
        href = self._list_href(list_id)
        r = await self._req("REPORT", self._url(href), body=_SYNC_COLLECTION.format(token=xml_escape(token)),
                            headers={"Depth": "1"})
        if r.status_code in (403, 409, 412, 507) and token:
            raise SyncTokenInvalid(token)
        if r.status_code == 404:
            raise ApiError(404, "tasks.not_found", "list not found")
        if r.status_code != 207:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise ApiError(502, "tasks.provider_error", "unreadable answer from the task server")
        new_token = (root.findtext(_q("d:sync-token")) or "").strip()
        changed: Dict[str, str] = {}
        deleted: Set[str] = set()
        base = urlsplit(self._url(href)).path.rstrip("/")
        for resp in root.findall(_q("d:response")):
            h = (resp.findtext(_q("d:href")) or "").strip()
            path = urlsplit(h).path.rstrip("/")
            if not path or path == base:
                continue
            name = path.rsplit("/", 1)[-1]
            status = resp.findtext(_q("d:status")) or ""
            if " 404 " in f"{status} ":
                deleted.add(name)
                continue
            etag = (self._ok_prop(resp).findtext(_q("d:getetag")) or "").strip()
            if etag:
                changed[name] = etag
        return new_token, changed, deleted

    async def multiget(self, list_id: str, names: List[str]) -> List[Task]:
        """The tasks `names` of a list in one REPORT (unknown names are skipped)."""
        if not names:
            return []
        href = self._list_href(list_id)
        hrefs = "".join(f"<d:href>{xml_escape(href + n)}</d:href>" for n in names
                        if _TASK_ID_RE.match(n or ""))
        r = await self._req("REPORT", self._url(href), body=_MULTIGET.format(hrefs=hrefs), headers={"Depth": "1"})
        if r.status_code != 207:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        out: List[Task] = []
        for resp in self._multistatus(r):
            h = (resp.findtext(_q("d:href")) or "").strip()
            prop = self._ok_prop(resp)
            data = prop.findtext(_q("c:calendar-data"))
            if not h or not data:
                continue
            t = self._parse_task(list_id, h.rstrip("/").rsplit("/", 1)[-1], data,
                                 (prop.findtext(_q("d:getetag")) or "").strip() or None)
            if t is not None:
                out.append(t)
        return out

    async def activities(self, since: Optional[int], limit: int = 100) -> Optional[Tuple[List[Dict[str, Any]], Optional[int]]]:
        """One page of Nextcloud's Activity stream, filter `calendar_todo`
        (to-dos created / changed / completed / deleted, by whom). `since`
        None → the newest page; else the activities after `since`, oldest
        first. `(activities, last_given_id)`; `([], since)` when nothing is
        new (HTTP 304). None when the Activity app is not there (disabled,
        not Nextcloud, no permission)."""
        if not self.capabilities.attribution:
            return None                                 # not Nextcloud: nothing to ask, nothing to fail
        q = f"?limit={int(limit)}&sort=" + ("desc" if since is None else f"asc&since={int(since)}")
        url = f"{self.origin}/ocs/v2.php/apps/activity/api/v2/activity/calendar_todo{q}"
        try:
            r = await self._req("GET", url, headers={"OCS-APIRequest": "true", "Accept": "application/json"})
        except ApiError:
            return None
        if r.status_code == 304:
            return [], since
        if r.status_code != 200:
            return None
        try:
            data = (json.loads(r.content).get("ocs") or {}).get("data")
        except (ValueError, AttributeError):
            return None
        if not isinstance(data, list):
            return None
        ids = [a["activity_id"] for a in data if isinstance(a, dict) and isinstance(a.get("activity_id"), int)]
        # the cursor is the newest id seen (the header `X-Activity-Last-Given`
        # is the oldest of a descending page)
        last_id = max(ids + ([since] if since is not None else [])) if ids else since
        return [a for a in data if isinstance(a, dict)], last_id

    # ── sharing (Nextcloud) ─────────────────────────────────────────────────
    def _need_sharing(self) -> None:
        if not self.capabilities.sharing:
            raise ApiError(501, "tasks.unsupported", SHARING_UNSUPPORTED)

    async def shares(self, list_id: str) -> List[Share]:
        if not self.capabilities.sharing:
            return []                                   # nobody can have been invited on a server without it
        href = self._list_href(list_id)
        r = await self._req("PROPFIND", self._url(href), body=_PROPFIND_LISTS, headers={"Depth": "0"})
        if r.status_code != 207:
            raise ApiError(502, "tasks.provider_error", f"task server answered HTTP {r.status_code}")
        out: List[Share] = []
        for resp in self._multistatus(r):
            inv = self._ok_prop(resp).find(_q("oc:invite"))
            if inv is None:
                continue
            for u in inv.findall(_q("oc:user")):
                h = (u.findtext(_q("d:href")) or "").strip()
                if not h.startswith("principal:principals/users/"):
                    continue
                access = u.find(_q("oc:access"))
                write = access is not None and access.find(_q("oc:read-write")) is not None
                out.append(Share(principal=h.rsplit("/", 1)[-1],
                                 display=(u.findtext(_q("oc:common-name")) or "").strip(), write=write))
        return out

    async def _share_post(self, list_id: str, body: str) -> None:
        href = self._list_href(list_id)
        r = await self._req("POST", self._url(href), body=body)
        if r.status_code == 403:
            raise ApiError(403, "tasks.read_only", "only the owner can share this list")
        if r.status_code not in (200, 204):
            raise ApiError(502, "tasks.provider_error", f"sharing failed (HTTP {r.status_code})")

    async def share(self, list_id: str, principal: str, write: bool) -> None:
        self._need_sharing()
        rw = "<oc:read-write/>" if write else ""
        await self._share_post(list_id, (
            '<?xml version="1.0"?><oc:share xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><oc:set>'
            f'<d:href>principal:principals/users/{xml_escape(principal)}</d:href>{rw}</oc:set></oc:share>'))

    async def unshare(self, list_id: str, principal: str) -> None:
        self._need_sharing()
        await self._share_post(list_id, (
            '<?xml version="1.0"?><oc:share xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns"><oc:remove>'
            f'<d:href>principal:principals/users/{xml_escape(principal)}</d:href></oc:remove></oc:share>'))


# ── registration (registry.py) ──────────────────────────────────────────────

def _caldav_creds(*cfgs: Dict[str, Any]) -> Optional[Tuple[str, str, str]]:
    """First config with url+user+password; `tasks` uses url/user/password too."""
    for c in cfgs:
        url, user, pwd = (str(c.get(k) or "").strip() for k in ("url", "user", "password"))
        if url and user and pwd:
            return url.rstrip("/"), user, pwd
    return None


async def _build(ctx: BuildCtx) -> Optional[CalDavBackend]:
    """The person's `tasks` connector, else their `caldav`, else their `nextcloud` one."""
    caldav_cfg = await ctx.conf("caldav")
    creds = _caldav_creds(ctx.cfg, caldav_cfg, await ctx.conf("nextcloud"))
    if not creds:
        return None
    # the server type is the person's, from the connector they filled in (tasks, else calendar)
    flavor = str(ctx.cfg.get("flavor") or caldav_cfg.get("flavor") or "")
    return await CalDavBackend(*creds, tz=ctx.tz, flavor=flavor).discover()


STORE = StoreSpec("caldav", "CalDAV", _build, default=True, order=0)
