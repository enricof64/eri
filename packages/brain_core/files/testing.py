# SPDX-License-Identifier: MPL-2.0
"""An in-memory WebDAV server for tests: `httpx.MockTransport` with a real tree behind it.

Not a mock of canned answers: it keeps a file tree and implements PROPFIND (Depth 0/1; `Depth: infinity` is REFUSED,
like most real servers), GET, PUT (honouring `If-None-Match: *` unless told otherwise), MKCOL, MOVE (`Overwrite: F` ->
412), DELETE, Basic auth (401), a quota (507) and, on request, a href of another origin in the listing. Hrefs are
written the way sabre/dav writes them (a few characters stay unescaped) and XML-escaped, so the `&amp;` trap of the
document ids is exercised for real.
"""
from __future__ import annotations

import hashlib
import itertools
import time
from typing import Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape

import httpx

SABRE_SAFE = "/-_.~!$&'()*+,;=:@"


class FakeDav:
    def __init__(self, base: str = "/dav", user: str = "alice", password: str = "pw", *,
                 origin: str = "http://files.example", honour_if_none_match: bool = True, quota: Optional[int] = None,
                 inject_foreign_href: bool = False, nextcloud_extras: bool = False, absolute_hrefs: bool = False):
        self.base, self.user, self.password, self.origin = base.rstrip("/"), user, password, origin
        self.honour_inm, self.quota, self.foreign = honour_if_none_match, quota, inject_foreign_href
        self.extras, self.absolute = nextcloud_extras, absolute_hrefs
        self.files: Dict[str, bytes] = {}          # "/A/B.txt" -> data
        self.dirs = {"/"}
        self.tags: Dict[str, List[str]] = {}
        self.log: List[tuple] = []
        self._clock = itertools.count(1)
        self._mtime: Dict[str, int] = {}
        self.transport = httpx.MockTransport(self.handle)

    # ── helpers
    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=self.transport, follow_redirects=False)

    def put_file(self, path: str, data: bytes = b"x") -> None:
        parts = [p for p in path.split("/") if p]
        for i in range(1, len(parts)):
            self.dirs.add("/" + "/".join(parts[:i]))
        self.files["/" + "/".join(parts)] = data
        self._mtime["/" + "/".join(parts)] = next(self._clock)

    def put_dir(self, path: str) -> None:
        parts = [p for p in path.split("/") if p]
        for i in range(1, len(parts) + 1):
            self.dirs.add("/" + "/".join(parts[:i]))

    def _rel(self, url: httpx.URL) -> Optional[str]:
        p = unquote(url.path)
        if p.rstrip("/") == self.base or p.startswith(self.base + "/"):
            return "/" + p[len(self.base):].strip("/") if p[len(self.base):].strip("/") else "/"
        return None

    def _href(self, rel: str, is_dir: bool) -> str:
        path = self.base + ("" if rel == "/" else rel) + ("/" if is_dir else "")
        enc = quote(path, safe=SABRE_SAFE)
        return (self.origin + enc) if self.absolute else enc

    def _etag(self, rel: str) -> str:
        data = self.files.get(rel, b"")
        return hashlib.md5(data + str(self._mtime.get(rel, 0)).encode()).hexdigest()[:16]

    def _response(self, rel: str) -> str:
        is_dir = rel in self.dirs
        href = escape(self._href(rel, is_dir))
        if is_dir:
            props = "<d:resourcetype><d:collection/></d:resourcetype>"
        else:
            data = self.files[rel]
            props = ("<d:resourcetype/>" f"<d:getcontentlength>{len(data)}</d:getcontentlength>"
                     "<d:getcontenttype>text/plain</d:getcontenttype>"
                     "<d:getlastmodified>Mon, 26 Jul 2026 20:12:16 GMT</d:getlastmodified>"
                     f'<d:getetag>"{self._etag(rel)}"</d:getetag>')
        if self.extras and rel in self.tags:
            props += "<nc:system-tags>" + "".join(f"<nc:system-tag>{escape(t)}</nc:system-tag>" for t in self.tags[rel]) \
                + "</nc:system-tags>"
        return f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"

    def _children(self, rel: str) -> List[str]:
        pre = "" if rel == "/" else rel
        kids = [p for p in list(self.dirs) + list(self.files) if p != "/" and p.rsplit("/", 1)[0] == pre]
        return sorted(set(kids))

    def _auth_ok(self, req: httpx.Request) -> bool:
        import base64
        h = req.headers.get("authorization", "")
        return h == "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()

    def _used(self) -> int:
        return sum(len(v) for v in self.files.values())

    # ── the server
    def handle(self, req: httpx.Request) -> httpx.Response:
        self.log.append((req.method, str(req.url), dict(req.headers)))
        if not self._auth_ok(req):
            return httpx.Response(401)
        if self.extras and req.url.path.endswith("/index.php/core/preview.png"):
            return httpx.Response(200, content=b"\x89PNG-preview", headers={"content-type": "image/png"})
        rel = self._rel(req.url)
        if rel is None:
            return httpx.Response(404)
        m = req.method
        if m == "PROPFIND":
            depth = req.headers.get("depth", "infinity")
            if depth == "infinity":
                return httpx.Response(403, text="Depth infinity is not allowed")
            if rel not in self.dirs and rel not in self.files:
                return httpx.Response(404)
            items = [rel] + (self._children(rel) if depth == "1" and rel in self.dirs else [])
            body = "".join(self._response(p) for p in items)
            if self.foreign and depth == "1":
                body += ("<d:response><d:href>http://evil.example/steal/</d:href><d:propstat><d:prop>"
                         "<d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>")
            return httpx.Response(207, content=(
                '<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:nc="http://nextcloud.org/ns">'
                + body + "</d:multistatus>").encode(), headers={"content-type": "application/xml"})
        if m == "GET":
            if rel in self.files:
                return httpx.Response(200, content=self.files[rel])
            return httpx.Response(404)
        if m == "MKCOL":
            if rel in self.dirs or rel in self.files:
                return httpx.Response(405)
            if rel.rsplit("/", 1)[0] or "/" not in self.dirs:
                parent = rel.rsplit("/", 1)[0] or "/"
                if parent not in self.dirs:
                    return httpx.Response(409)
            self.dirs.add(rel)
            return httpx.Response(201)
        if m == "PUT":
            parent = rel.rsplit("/", 1)[0] or "/"
            if parent not in self.dirs:
                return httpx.Response(409)
            exists = rel in self.files
            if exists and self.honour_inm and req.headers.get("if-none-match") == "*":
                return httpx.Response(412)
            data = req.content
            if self.quota is not None and self._used() + len(data) > self.quota:
                return httpx.Response(507)
            self.files[rel] = data
            self._mtime[rel] = next(self._clock)
            return httpx.Response(204 if exists else 201)
        if m == "DELETE":
            if rel in self.files:
                del self.files[rel]
                return httpx.Response(204)
            if rel in self.dirs and rel != "/":
                for p in [p for p in self.files if p.startswith(rel + "/")]:
                    del self.files[p]
                for d in [d for d in self.dirs if d == rel or d.startswith(rel + "/")]:
                    self.dirs.discard(d)
                return httpx.Response(204)
            return httpx.Response(404)
        if m == "MOVE":
            dest = urlsplit(req.headers.get("destination", ""))
            drel = self._rel(httpx.URL(dest.geturl()))
            if drel is None or (rel not in self.files and rel not in self.dirs):
                return httpx.Response(404)
            if (drel in self.files or drel in self.dirs) and req.headers.get("overwrite", "T") == "F":
                return httpx.Response(412)
            if rel in self.files:
                self.files[drel] = self.files.pop(rel)
                self._mtime[drel] = next(self._clock)
            else:
                for p in [p for p in self.files if p.startswith(rel + "/")]:
                    self.files[drel + p[len(rel):]] = self.files.pop(p)
                for d in [d for d in self.dirs if d == rel or d.startswith(rel + "/")]:
                    self.dirs.discard(d)
                    self.dirs.add(drel + d[len(rel):])
            return httpx.Response(201)
        return httpx.Response(405)
