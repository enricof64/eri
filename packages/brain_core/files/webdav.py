# SPDX-License-Identifier: MPL-2.0
"""Generic WebDAV (RFC 4918) file store.

Speaks the standard only: PROPFIND (`Depth: 0/1`, never `infinity`), GET, PUT (`If-None-Match: *` to never overwrite),
MKCOL, MOVE, DELETE. No call of a particular product. `flavor` is a PRESET for where a person's files live under the
server URL, not a mode:

* `generic`   the URL is the person's WebDAV root exactly as the server shows it (SFTPGo, rclone, Apache mod_dav, a NAS);
* `nextcloud` / `owncloud`  `<url>/remote.php/dav/files/<user>/` is built from the server URL (the layout both use).

The HTTP client is injected (brain-assist passes its shared one, which tests replace with a MockTransport); without one
a private client is created and closed with `aclose()`.

Safety: no redirects, Basic credentials only ever go to the origin of `url` (a href of another origin is ignored and a
request URL of another origin is refused), no credentials in messages or logs, and for kinds that are new (`guard_kind`)
the SSRF guard of `brain_core.netguard` runs before the request (cached verdict, as the CalDAV client does).
"""
from __future__ import annotations

import html
import logging
import re
from typing import Any, AsyncIterator, Callable, Dict, List, Optional
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as _xml_escape

import httpx

from .base import (AccessDenied, BadResponse, Capabilities, Entry, Exists, FileStore, NoSpace, NotFound,
                   StoreError, TooLarge, Unavailable, norm_path)

log = logging.getLogger("brain_core.files")

LAYOUT_FLAVORS = ("nextcloud", "owncloud")        # `<url>/remote.php/dav/files/<user>/`
FLAVORS = ("generic",) + LAYOUT_FLAVORS

_PROPFIND_LIGHT = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/>'
                   b'</d:prop></d:propfind>')
_PROPFIND_FULL = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/>'
                  b'<d:getcontentlength/><d:getcontenttype/><d:getlastmodified/><d:getetag/>'
                  b'</d:prop></d:propfind>')
_RAW_RESPONSE = re.compile(r"<(?:[\w.-]+:)?response[ >].*?</(?:[\w.-]+:)?response>", re.DOTALL)
_RAW_HREF = re.compile(r"<(?:[\w.-]+:)?href[^>]*>([^<]*)</(?:[\w.-]+:)?href>")

UPLOAD_TIMEOUT_S = 120.0
GUARD_REFUSED = "indirizzo non consentito dalla guardia di rete (OUTBOUND_ALLOWED_NETWORKS)"


def _origin_of(url: str):
    u = urlsplit(url)
    scheme = u.scheme.lower()
    try:
        port = u.port
    except ValueError:
        port = None
    return (scheme, (u.hostname or "").lower(), port or (443 if scheme == "https" else 80))


class WebDavStore(FileStore):
    provider = "webdav"
    capabilities = Capabilities()

    def __init__(self, url: str, user: str, password: str, root: str = "", *, flavor: str = "generic",
                 client: Optional[Callable[[], httpx.AsyncClient]] = None, tls_verify: Any = True,
                 guard_kind: Optional[str] = None, timeout: float = 20.0, upload_timeout: float = UPLOAD_TIMEOUT_S,
                 label: str = ""):
        if flavor not in FLAVORS:
            raise ValueError(f"unknown WebDAV flavor {flavor!r}")
        self.url = (url or "").strip().rstrip("/")
        self.user, self.password, self.root, self.flavor = user, password, root, flavor
        self._client_factory, self._own, self.tls_verify = client, None, tls_verify
        self.guard_kind, self.timeout, self.upload_timeout = guard_kind, timeout, upload_timeout
        self.label = label or ("WebDAV" if flavor == "generic" else flavor.capitalize())
        self._origin = _origin_of(self.url)

    # ── addressing ──────────────────────────────────────────────────────────
    def dav(self, path: str = "") -> str:
        """The URL of `path` (relative to the root). Segments are percent-encoded one by one, exactly as the
        Nextcloud code always did: `<url>/remote.php/dav/files/<user>/<root>/<path>`."""
        segs = [s for s in (self.root + "/" + path).split("/") if s]
        tail = "/".join(quote(s) for s in segs)
        if self.flavor in LAYOUT_FLAVORS:
            return f"{self.url}/remote.php/dav/files/{quote(self.user)}/" + tail
        return f"{self.url}/" + tail

    def display(self, path: str) -> str:
        """Path as the person sees it in the service's own UI (with the mandatory root)."""
        return "/" + "/".join(s for s in (self.root + "/" + path).split("/") if s)

    def rel_of(self, href: str) -> str:
        """The path (relative to the store root) of a server href; "" when the href is not below the root."""
        return self._rel(href)

    def _rel(self, href: str) -> str:
        base = unquote(urlsplit(self.dav("")).path).rstrip("/")
        p = unquote(urlsplit(href).path).rstrip("/")
        return "/" + p[len(base):].strip("/") if p.startswith(base) else ""

    # ── transport ───────────────────────────────────────────────────────────
    def _client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        if self._own is None or self._own.is_closed:
            self._own = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0), follow_redirects=False,
                                          verify=self.tls_verify)
        return self._own

    async def aclose(self) -> None:
        if self._own is not None and not self._own.is_closed:
            await self._own.aclose()
        self._own = None

    async def _guard(self) -> None:
        if not self.guard_kind:
            return
        from .. import netguard
        try:
            await netguard.guard(self.url, self.guard_kind)
        except netguard.BlockedURL:
            raise Unavailable(f"{self.label}: {GUARD_REFUSED}.")

    def _same_origin(self, url: str) -> None:
        if _origin_of(url) != self._origin:
            raise Unavailable(f"{self.label}: indirizzo fuori dal server collegato, richiesta annullata.")

    async def request(self, method: str, url: str, *, timeout: Optional[float] = None, **kw) -> httpx.Response:
        """One request with the account's Basic auth. `url` must be on the origin of the store."""
        self._same_origin(url)
        await self._guard()
        try:
            return await self._client().request(method, url, auth=httpx.BasicAuth(self.user, self.password),
                                                timeout=timeout or self.timeout, **kw)
        except httpx.TimeoutException:
            raise Unavailable(f"{self.label} non risponde (timeout).")
        except httpx.HTTPError as e:
            raise Unavailable(f"{self.label} non raggiungibile ({type(e).__name__}).")

    def _fail(self, what: str, r: httpx.Response) -> StoreError:
        c = r.status_code
        if c == 401:
            return AccessDenied(f"{self.label} ha rifiutato le credenziali del connettore.", status=c)
        if c == 403:
            return AccessDenied(f"{self.label}: {what} (HTTP 403, permessi insufficienti).", status=c)
        if c == 404:
            return NotFound(f"{self.label}: {what} (HTTP 404).", status=c)
        if c == 507:
            return NoSpace(f"{self.label}: spazio esaurito.", status=c)
        return StoreError(f"{self.label}: {what} (HTTP {c}).", status=c)

    # ── listing ─────────────────────────────────────────────────────────────
    def _parse(self, content: bytes, text: str) -> List[Entry]:
        try:
            root = ET.fromstring(content)
        except ET.ParseError:
            raise BadResponse(f"{self.label}: risposta WebDAV illeggibile.")
        # The RAW text of each <href> (entities undecoded) is what the ingest stores as a document id.
        raws = []
        for block in _RAW_RESPONSE.findall(text):
            m = _RAW_HREF.search(block)
            raws.append(m.group(1).strip() if m else "")
        responses = root.findall("{DAV:}response")
        use_raw = len(raws) == len(responses)
        out: List[Entry] = []
        for i, resp in enumerate(responses):
            href = (resp.findtext("{DAV:}href") or "").strip()
            if not href:
                continue
            doc_href = raws[i] if use_raw and html.unescape(raws[i]) == href else _xml_escape(href)
            if "://" in href or href.startswith("//"):
                if _origin_of(href) != self._origin:
                    log.warning("%s: href outside the server ignored", self.label)
                    continue                      # never follow (or send credentials to) another origin
                href, doc_href = urlsplit(href).path, urlsplit(doc_href).path
            rel = self._rel(href)
            is_dir = resp.find(".//{DAV:}resourcetype/{DAV:}collection") is not None
            size = (resp.findtext(".//{DAV:}getcontentlength") or "0").strip()
            etag = (resp.findtext(".//{DAV:}getetag") or "").strip().strip('"')
            tags = tuple(t.text.strip() for t in resp.iter("{http://nextcloud.org/ns}system-tag")
                         if (t.text or "").strip())
            out.append(Entry(name=rel.rsplit("/", 1)[-1], path=rel or "/", is_dir=is_dir,
                             size=int(size) if size.isdigit() else 0,
                             mime=(resp.findtext(".//{DAV:}getcontenttype") or "").split(";")[0].strip(),
                             modified=(resp.findtext(".//{DAV:}getlastmodified") or "").strip(),
                             etag=etag, href=href, doc_href=doc_href, tags=tags))
        return out

    async def _propfind(self, path: str, depth: str, body: bytes = _PROPFIND_FULL) -> Optional[List[Entry]]:
        url = self.dav(path)
        r = await self.request("PROPFIND", url.rstrip("/") + ("/" if depth == "1" else ""),
                               headers={"Depth": depth, "Content-Type": "application/xml"}, content=body)
        if r.status_code == 404:
            return None
        if r.status_code != 207:
            raise self._fail("elenco non riuscito", r)
        return self._parse(r.content, r.text)

    async def stat(self, path: str) -> Optional[Entry]:
        items = await self._propfind(path, "0")
        return items[0] if items else None

    async def children(self, path: str) -> Optional[List[Entry]]:
        items = await self._propfind(path, "1")
        if items is None:
            return None
        me = norm_path(path)
        return [e for e in items if e.path != me]

    async def exists(self, path: str) -> bool:
        r = await self.request("PROPFIND", self.dav(path), headers={"Depth": "0"}, content=_PROPFIND_LIGHT)
        if r.status_code in (207, 200):
            return True
        if r.status_code == 404:
            return False
        raise self._fail("controllo del file non riuscito", r)

    async def walk(self, path: str = "/", *, max_dirs: int = 5000, skip_dir=None,
                   marker: str = "") -> AsyncIterator[Entry]:
        queue, seen = [norm_path(path)], set()
        while queue:
            cur = queue.pop(0)
            if cur in seen:
                continue
            seen.add(cur)
            if len(seen) > max_dirs:
                raise StoreError(f"{self.label}: troppe cartelle (limite {max_dirs}), passata interrotta.")
            kids = await self.children(cur)
            if kids is None:
                continue
            if marker and any((not e.is_dir) and e.name == marker for e in kids):
                continue                                  # the whole subtree is out (`.nobrain`)
            for e in kids:
                if e.is_dir:
                    if skip_dir is not None and skip_dir(e):
                        continue
                    queue.append(e.path)
                yield e

    # ── reading ─────────────────────────────────────────────────────────────
    async def read(self, path: str, max_bytes: Optional[int] = None) -> bytes:
        r = await self.request("GET", self.dav(path), timeout=60.0)
        if r.status_code == 404:
            raise NotFound("File non trovato.", status=404)
        if r.status_code != 200:
            raise self._fail("lettura non riuscita", r)
        if max_bytes is not None and len(r.content) > max_bytes:
            raise TooLarge(f"File troppo grande ({len(r.content)} byte).")
        return r.content

    async def download_to(self, path: str, dest: str, max_bytes: Optional[int] = None) -> int:
        url = self.dav(path)
        self._same_origin(url)
        await self._guard()
        n = 0
        try:
            async with self._client().stream("GET", url, auth=httpx.BasicAuth(self.user, self.password),
                                             timeout=60.0) as r:
                if r.status_code == 404:
                    raise NotFound("File non trovato.", status=404)
                if r.status_code != 200:
                    raise self._fail("lettura non riuscita", r)
                with open(dest, "wb") as fh:
                    async for chunk in r.aiter_bytes():
                        n += len(chunk)
                        if max_bytes is not None and n > max_bytes:
                            raise TooLarge("File troppo grande.")
                        fh.write(chunk)
        except httpx.TimeoutException:
            raise Unavailable(f"{self.label} non risponde (timeout).")
        except httpx.HTTPError as e:
            raise Unavailable(f"{self.label} non raggiungibile ({type(e).__name__}).")
        return n

    # ── writing ─────────────────────────────────────────────────────────────
    async def mkdir(self, path: str) -> None:
        r = await self.request("MKCOL", self.dav(path))
        if r.status_code in (201, 405):                    # 405 = it already exists
            return
        seg = norm_path(path).rsplit("/", 1)[-1]
        raise StoreError(f"{self.label}: cartella «{seg}» non creata (HTTP {r.status_code}).", status=r.status_code)

    async def _put(self, path: str, data: Any, mime: str, headers: Dict[str, str]) -> httpx.Response:
        return await self.request("PUT", self.dav(path), timeout=self.upload_timeout, content=data,
                                  headers={"Content-Type": mime or "application/octet-stream", **headers})

    async def write_new(self, folder: str, name: str, data: Any, mime: str = "") -> str:
        f = norm_path(folder)
        replayable = isinstance(data, (bytes, bytearray))
        if self.flavor == "generic" and replayable and await self.exists(f"{f}/{name}"):
            # Not every server honours `If-None-Match: *`: never trust it alone on an unknown one.
            name = await self.free_name(f, name)
        for _ in range(5):
            r = await self._put(f"{f}/{name}", data, mime, {"If-None-Match": "*"})
            if r.status_code in (201, 204):
                return name
            if r.status_code == 412:
                if not replayable:
                    raise Exists(f"{self.label}: «{name}» esiste già.", status=412)
                name = await self.free_name(f, name)
                continue
            raise self._fail("caricamento non riuscito", r)
        raise Exists(f"{self.label}: il nome continua a risultare occupato, caricamento annullato.")

    async def write_replace(self, folder: str, name: str, data: Any, mime: str = "") -> str:
        r = await self._put(f"{norm_path(folder)}/{name}", data, mime, {})
        if r.status_code in (200, 201, 204):
            return name
        raise self._fail("caricamento non riuscito", r)

    async def move(self, src: str, dst: str, *, overwrite: bool = False) -> None:
        r = await self.request("MOVE", self.dav(src),
                               headers={"Destination": self.dav(dst), "Overwrite": "T" if overwrite else "F"})
        if r.status_code in (201, 204):
            return
        if r.status_code == 412:
            raise Exists(f"{self.label}: la destinazione esiste già.", status=412)
        raise self._fail("spostamento non riuscito", r)

    async def delete(self, path: str) -> None:
        r = await self.request("DELETE", self.dav(path))
        if r.status_code in (200, 204):
            return
        raise self._fail("eliminazione non riuscita", r)
