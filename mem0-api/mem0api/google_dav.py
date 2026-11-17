"""The person's own Nextcloud, over CalDAV, for the Google mirror.

Only what the mirror needs: create ITS calendar, put/delete event resources inside it,
list ETags, delete it. Every path is built from the calendar's slug (`google-…`, recorded
when WE created it); nothing here can address any other calendar of the person.
No redirects are followed; credentials never appear in an exception message.
"""
import re
import xml.etree.ElementTree as ET
from typing import Dict, Optional
from urllib.parse import quote, unquote, urlsplit

import httpx

NS = {"d": "DAV:"}
SLUG_RX = re.compile(r"^google-g[0-9a-f]{12}-[0-9a-f]{8}$")


class DavError(Exception):
    def __init__(self, code: str, status: int = 0):
        super().__init__(code)
        self.code, self.status = code, status


class Dav:
    """`home` = the person's calendar-home collection URL (…/calendars/<user>/)."""

    def __init__(self, home: str, user: str, password: str, client: Optional[httpx.AsyncClient] = None):
        self.home = home.rstrip("/") + "/"
        self._auth = (user, password)
        self._cl = client or httpx.AsyncClient(timeout=30, follow_redirects=False)

    async def aclose(self):
        await self._cl.aclose()

    def url(self, slug: str, filename: str = "") -> str:
        if not SLUG_RX.match(slug):
            raise DavError("dav.bad_slug")          # never address a calendar we did not create
        return f"{self.home}{slug}/" + (quote(filename) if filename else "")

    async def _req(self, method: str, url: str, **kw) -> httpx.Response:
        try:
            return await self._cl.request(method, url, auth=self._auth, **kw)
        except httpx.HTTPError as e:
            raise DavError(f"dav.unreachable.{type(e).__name__}")

    async def exists(self, slug: str) -> bool:
        r = await self._req("PROPFIND", self.url(slug), headers={"Depth": "0", "Content-Type": "application/xml"},
                            content='<d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>')
        if r.status_code == 404:
            return False
        if r.status_code in (200, 207):
            return True
        raise DavError("dav.propfind", r.status_code)

    async def create(self, slug: str, displayname: str) -> None:
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<c:mkcalendar xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:d="DAV:"><d:set><d:prop>'
                f'<d:displayname>{_esc(displayname)}</d:displayname>'
                '<c:supported-calendar-component-set><c:comp name="VEVENT"/></c:supported-calendar-component-set>'
                '</d:prop></d:set></c:mkcalendar>')
        r = await self._req("MKCALENDAR", self.url(slug), headers={"Content-Type": "application/xml"}, content=body)
        if r.status_code not in (201, 200):
            raise DavError("dav.mkcalendar", r.status_code)

    async def rename(self, slug: str, displayname: str) -> None:
        body = ('<?xml version="1.0" encoding="utf-8"?><d:propertyupdate xmlns:d="DAV:"><d:set><d:prop>'
                f'<d:displayname>{_esc(displayname)}</d:displayname></d:prop></d:set></d:propertyupdate>')
        r = await self._req("PROPPATCH", self.url(slug), headers={"Content-Type": "application/xml"}, content=body)
        if r.status_code not in (200, 207):
            raise DavError("dav.proppatch", r.status_code)

    async def put(self, slug: str, filename: str, ics: str) -> None:
        r = await self._req("PUT", self.url(slug, filename), content=ics.encode("utf-8"),
                            headers={"Content-Type": "text/calendar; charset=utf-8"})
        if r.status_code == 404:
            raise DavError("dav.calendar_missing", 404)
        if r.status_code not in (200, 201, 204):
            raise DavError("dav.put", r.status_code)

    async def delete(self, slug: str, filename: str = "") -> None:
        r = await self._req("DELETE", self.url(slug, filename))
        if r.status_code not in (200, 204, 404):
            raise DavError("dav.delete", r.status_code)

    async def etags(self, slug: str) -> Dict[str, str]:
        """{filename: etag} of every object in the calendar."""
        r = await self._req("PROPFIND", self.url(slug), headers={"Depth": "1", "Content-Type": "application/xml"},
                            content='<d:propfind xmlns:d="DAV:"><d:prop><d:getetag/></d:prop></d:propfind>')
        if r.status_code == 404:
            raise DavError("dav.calendar_missing", 404)
        if r.status_code != 207:
            raise DavError("dav.propfind", r.status_code)
        out: Dict[str, str] = {}
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise DavError("dav.bad_xml")
        base = urlsplit(self.url(slug)).path.rstrip("/")
        for resp in root.findall("d:response", NS):
            href = unquote(urlsplit((resp.findtext("d:href", "", NS) or "").strip()).path)
            if href.rstrip("/") == unquote(base) or not href.endswith(".ics"):
                continue
            et = (resp.findtext(".//d:getetag", "", NS) or "").strip().strip('"')
            out[href.rsplit("/", 1)[-1]] = et
        return out


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
