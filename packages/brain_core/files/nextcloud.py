# SPDX-License-Identifier: MPL-2.0
"""Nextcloud as a file provider: generic WebDAV plus the optional extras only Nextcloud has.

The extras are declared as capability flags (`tags`, `trash`, `preview`, `deep_link`, `versions`); a caller asks
`store.capabilities.tags` before relying on them, and the same methods on any other provider raise `Unsupported`
with a readable message instead of failing.
"""
from __future__ import annotations

import os
from typing import List, Optional, Tuple
from urllib.parse import quote
from xml.etree import ElementTree as ET

from .base import BadResponse, Capabilities, Entry
from .webdav import WebDavStore

NC_NS = "http://nextcloud.org/ns"
_TAGS_PROPFIND = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns">'
                  b'<d:prop><nc:system-tags/></d:prop></d:propfind>')


class NextcloudStore(WebDavStore):
    provider = "nextcloud"
    capabilities = Capabilities(tags=True, trash=True, preview=True, deep_link=True, versions=True)

    def __init__(self, url: str, user: str, password: str, root: str = "", *, public_url: str = "", **kw):
        kw.setdefault("flavor", "nextcloud")
        kw.setdefault("label", "Nextcloud")
        super().__init__(url, user, password, root, **kw)
        self.public_url = (public_url or os.getenv("PUBLIC_NEXTCLOUD_URL") or "").strip().rstrip("/")

    async def tags(self, path: str) -> List[str]:
        r = await self.request("PROPFIND", self.dav(path), headers={"Depth": "0"}, content=_TAGS_PROPFIND)
        if r.status_code == 404:
            return []
        if r.status_code != 207:
            raise self._fail("controllo dei tag non riuscito", r)
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise BadResponse(f"{self.label}: risposta WebDAV illeggibile.")
        return [(t.text or "").strip() for t in root.iter(f"{{{NC_NS}}}system-tag") if (t.text or "").strip()]

    async def preview(self, path: str, width: int = 512, height: int = 512) -> Tuple[bytes, str]:
        url = (f"{self.url}/index.php/core/preview.png?file={quote(self.display(path))}"
               f"&x={width}&y={height}&a=true&mimeFallback=false")
        r = await self.request("GET", url, timeout=30.0)
        if r.status_code != 200 or not r.content:
            raise self._fail("anteprima non disponibile", r)
        return r.content, r.headers.get("content-type", "image/png")

    async def list_trash(self) -> List[Entry]:
        url = f"{self.url}/remote.php/dav/trashbin/{quote(self.user, safe='')}/trash/"
        r = await self.request("PROPFIND", url, headers={"Depth": "1"})
        if r.status_code in (404, 405, 501):
            return []                                # the trash app is off: deletes there are permanent
        if r.status_code != 207:
            raise self._fail("cestino non leggibile", r)
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            raise BadResponse(f"{self.label}: risposta WebDAV illeggibile.")
        out = []
        for resp in root.findall("{DAV:}response")[1:]:
            href = (resp.findtext("{DAV:}href") or "").strip()
            out.append(Entry(name=href.rstrip("/").rsplit("/", 1)[-1], path=href,
                             is_dir=resp.find(".//{DAV:}resourcetype/{DAV:}collection") is not None, href=href))
        return out

    def deep_link(self, folder: str, name: str = "") -> Optional[str]:
        if not self.public_url:
            return None
        d = self.display(folder)
        if not name:
            return f"{self.public_url}/index.php/apps/files/?dir={quote(d)}"
        return f"{self.public_url}/index.php/apps/files/?dir={quote(d)}&scrollto={quote(name)}"
