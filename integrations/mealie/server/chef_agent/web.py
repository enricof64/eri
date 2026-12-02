# SPDX-License-Identifier: AGPL-3.0-only
"""Fetching a web page for ERI Chef WITHOUT letting anybody else's DNS decide where.

Mealie used to be handed the URL (`/recipes/test-scrape-url`, `/recipes/create/url`):
it re-resolved the name and followed 301/302 from inside the Docker network, so a
public page that redirected to http://mem0-api:8000 or a LAN service got past a check
done once on the first URL (V3-C2). Now THIS service fetches the page:

- every hop (the URL, then each `Location`) goes through `brain_core.netguard.vet(
  allowlist=False)`: http(s) only, no credentials, every resolved address public
  (RFC 1918, loopback, link-local, CGNAT/Tailscale, ULA, cloud metadata refused);
- the connection goes to the VETTED address (`Target.pinned()`: URL rewritten to the
  IP, `Host` and TLS SNI keep the name), so a DNS answer that changes between the
  check and the connection (rebinding) cannot redirect it;
- redirects are never followed by the client: at most MAX_HOPS, followed by hand and
  re-vetted, ports 80/443 only;
- a size cap, a total time budget, text content types only;
- the page (or, better, its schema.org Recipe) is what Mealie receives, never the URL.

Errors that reach the model say «URL non ammesso» and nothing about which address
or name was refused: the difference between «cannot resolve» and «private» would
otherwise tell a prompt-injected model which internal names exist.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from brain_core import netguard

log = logging.getLogger("chef-agent.web")

TRANSPORT: Optional[httpx.AsyncBaseTransport] = None     # tests: a fake web
MAX_HOPS = 5
MAX_PAGE_BYTES = 2_000_000
MAX_IMAGE_BYTES = 6_000_000
TOTAL_S = 20.0
PORTS = (80, 443)
UA = ("Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0 ERI-Chef")
HTML_TYPES = ("text/html", "application/xhtml+xml", "")            # a missing Content-Type is tolerated
IMAGE_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}

NOT_ALLOWED = "URL non ammesso: solo pagine pubbliche http(s) (porte 80/443)"


class WebError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass
class Page:
    url: str          # the URL the content really came from (after redirects)
    body: bytes
    ctype: str
    charset: str

    @property
    def text(self) -> str:
        try:
            return self.body.decode(self.charset or "utf-8", "replace")
        except LookupError:
            return self.body.decode("utf-8", "replace")


def _clean(url: str) -> str:
    u = urlsplit((url or "").strip())
    return urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))        # no fragment


async def _vet(url: str) -> netguard.Target:
    try:
        t = await netguard.vet(_clean(url), allowlist=False)
    except netguard.BlockedURL as e:
        log.info("URL refused: %s", e)                                  # the reason stays in the log
        raise WebError(422, NOT_ALLOWED) from None
    if t.port not in PORTS:
        raise WebError(422, NOT_ALLOWED)
    return t


async def _hop(target: netguard.Target, budget: float, limit: int, accept: Tuple[str, ...]):
    """One request to the vetted address: ('redirect', location) or ('body', Page)."""
    url, extra, ext = target.pinned()
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, transport=TRANSPORT,
                                 timeout=httpx.Timeout(budget, connect=min(budget, 5.0))) as c:
        req = c.build_request("GET", url, headers={"User-Agent": UA, "Accept-Language": "it,en;q=0.8",
                                                   "Accept": ", ".join(accept) + ", */*;q=0.1", **extra},
                              extensions=ext)
        resp = await c.send(req, stream=True)
        try:
            if resp.is_redirect and resp.headers.get("location"):
                return "redirect", resp.headers["location"]
            if resp.status_code >= 400:
                raise WebError(502 if resp.status_code >= 500 else 422,
                               f"la pagina ha risposto HTTP {resp.status_code}")
            ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype not in accept:
                raise WebError(422, "il link non è una pagina HTML" if "text/html" in accept
                               else "il link non è un'immagine")
            chunks, size = [], 0
            async for chunk in resp.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size > limit:
                    raise WebError(422, "pagina troppo grande")
            return "body", Page(url="", body=b"".join(chunks), ctype=ctype,
                                charset=resp.charset_encoding or "")
        finally:
            await resp.aclose()


async def fetch(url: str, *, accept: Tuple[str, ...] = HTML_TYPES, limit: Optional[int] = None) -> Page:
    """GET `url` through the guard. WebError(422) = refused/unusable, 502 = unreachable."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + TOTAL_S
    limit = limit or MAX_PAGE_BYTES
    url = _clean(url)
    for _ in range(MAX_HOPS + 1):
        target = await _vet(url)
        left = deadline - loop.time()
        if left <= 0:
            raise WebError(504, "la pagina non risponde in tempo")
        try:
            kind, val = await asyncio.wait_for(_hop(target, left, limit, accept), left)
        except asyncio.TimeoutError:
            raise WebError(504, "la pagina non risponde in tempo") from None
        except httpx.HTTPError as e:
            raise WebError(502, f"pagina non raggiungibile ({type(e).__name__})") from None
        if kind == "body":
            val.url = url
            return val
        url = _clean(urljoin(url, val))                                 # re-vetted at the top of the loop
    raise WebError(422, "troppi reindirizzamenti")


# ── the schema.org Recipe of a page ──────────────────────────────────────────

_LD_RX = re.compile(r"<script\b[^>]*\btype\s*=\s*[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script\s*>",
                    re.I | re.S)


def _is_recipe(node: Any) -> bool:
    t = node.get("@type") if isinstance(node, dict) else None
    return (t == "Recipe") or (isinstance(t, list) and "Recipe" in t)


def _find_recipe(node: Any, depth: int = 0) -> Optional[Dict[str, Any]]:
    if depth > 6:
        return None
    if _is_recipe(node):
        return node
    if isinstance(node, list):
        for x in node:
            r = _find_recipe(x, depth + 1)
            if r:
                return r
    elif isinstance(node, dict):
        for k in ("@graph", "mainEntity", "mainEntityOfPage", "itemListElement", "item"):
            if k in node:
                r = _find_recipe(node[k], depth + 1)
                if r:
                    return r
    return None


def schema_recipe(page_html: str) -> Optional[Dict[str, Any]]:
    """The first schema.org Recipe in the page's JSON-LD blocks, or None."""
    for m in _LD_RX.finditer(page_html or ""):
        raw = html.unescape(m.group(1)).strip()
        if raw.startswith("<!--"):
            raw = re.sub(r"^<!--|-->$", "", raw).strip()
        try:
            doc = json.loads(raw)
        except ValueError:
            continue
        r = _find_recipe(doc)
        if r:
            return r
    return None


def image_url(rec: Dict[str, Any], base: str) -> str:
    """The recipe's image URL as an absolute string ('' if none)."""
    im = rec.get("image")
    for _ in range(3):
        if isinstance(im, list):
            im = im[0] if im else None
        elif isinstance(im, dict):
            im = im.get("url") or im.get("contentUrl")
        else:
            break
    return urljoin(base, im) if isinstance(im, str) and im.strip() else ""


def without_images(rec: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of the recipe Mealie may safely parse: its scraper downloads `image`
    from inside the server network, so the image is dropped here and uploaded by
    us after a guarded fetch."""
    out = {k: v for k, v in rec.items() if k not in ("image", "thumbnailUrl", "video", "url", "@id",
                                                       "mainEntityOfPage", "sameAs")}
    out["@context"] = "https://schema.org"
    return out
