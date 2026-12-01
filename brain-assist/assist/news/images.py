# SPDX-License-Identifier: AGPL-3.0-only
"""Article images for ERI News (SPEC §100).

Many feeds carry no image. After classification `news-poll` looks at the
article page once and takes its preview image (`og:image`, `twitter:image`,
`<link rel="image_src">`, JSON-LD `image`, in this order); the clients never
contact the article's or the image's site: `GET /v1/news/image/{story_id}`
fetches the image here, checks it, caches it on disk and serves it.

Every request is a third-party URL taken from a feed, so it goes through
`netguard` WITHOUT the LAN allowlist (public addresses only), to the vetted
address; at most `MAX_REDIRECTS` redirects, each one re-vetted; one deadline
per fetch; the body read in a stream and cut. No cookie is ever stored or
sent (own client, a cookie policy that refuses everything), no credentials,
the only `Referer` is the article's origin, on the image request. The log
says the story id, the host and the outcome, nothing else.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import time
from html.parser import HTMLParser
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from .. import http
from ..mcp_client import netguard
from . import store

log = logging.getLogger("brain-assist.news")

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36")
MAX_REDIRECTS = 3
TIMEOUT_S = 6.0
PAGE_BYTES = 512 * 1024
IMAGE_BYTES = 3 * 1024 * 1024
MAX_WIDTH = 800
MAX_PIXELS = 40_000_000           # decoded size refused above this (decompression bombs)
RETRY_AFTER_S = 24 * 3600
MAX_TRIES = 3                     # the first look and two retries, a day apart
CONCURRENCY = 4
FAIL_TTL_S = 3600                 # a failed image is not fetched again for an hour
# Magic bytes → the type served. SVG is never accepted (it is a document).
TYPES = ("image/jpeg", "image/png", "image/webp", "image/gif", "image/avif")
EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif",
       "image/avif": "avif"}


def _env_i(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


class _NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):  # noqa: D102 — never store
        return False

    def return_ok(self, cookie, request):  # noqa: D102 — never send
        return False


_client: Optional[httpx.AsyncClient] = None
_client_transport: Any = None


def _http() -> httpx.AsyncClient:
    """Own client (not `http.client()`): its jar refuses every cookie, so
    nothing an article site sets reaches another request. Same transport as
    the shared client, so the tests' mock applies."""
    global _client, _client_transport
    if _client is None or _client.is_closed or _client_transport is not http.TRANSPORT:
        _client = httpx.AsyncClient(transport=http.TRANSPORT, follow_redirects=False,
                                    cookies=CookieJar(policy=_NoCookies()),
                                    limits=httpx.Limits(max_connections=16, max_keepalive_connections=4))
        _client_transport = http.TRANSPORT
    return _client


def host_of(url: str) -> str:
    return (urlsplit(url or "").hostname or "?").lower()


def _clean(url: str) -> str:
    u = urlsplit((url or "").strip())
    return urlunsplit((u.scheme, u.netloc, u.path, u.query, ""))


class Refused(Exception):
    """Blocked, failed or not what was asked; the text is a short outcome."""


async def _get(url: str, max_bytes: int, accept: str, referer: Optional[str] = None,
               whole: bool = False) -> Tuple[str, str, bytes]:
    """GET `url` through the guard: (final url, content type, body).
    `whole`: a body over `max_bytes` is refused instead of cut."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + TIMEOUT_S
    url = _clean(url)
    for _ in range(MAX_REDIRECTS + 1):
        try:
            target = await netguard.vet(url, allowlist=False)
        except netguard.BlockedURL:
            raise Refused("blocked")
        purl, extra, ext = target.pinned()
        headers = {"User-Agent": UA, "Accept": accept, "Accept-Language": "it,en;q=0.8", **extra}
        if referer:
            headers["Referer"] = referer
        left = deadline - loop.time()
        if left <= 0:
            raise Refused("timeout")
        try:
            got = await asyncio.wait_for(_once(purl, headers, ext, left, max_bytes, whole), left)
        except (asyncio.TimeoutError, httpx.TimeoutException):
            raise Refused("timeout")
        except httpx.HTTPError as e:
            raise Refused(type(e).__name__)
        status, location, ctype, body = got
        if location is not None:
            url = _clean(urljoin(url, location))
            continue
        if status != 200:
            raise Refused(f"http_{status}")
        return url, ctype, body
    raise Refused("redirects")


async def _once(url: str, headers: Dict[str, str], ext: Dict[str, str], budget: float,
                max_bytes: int, whole: bool) -> Tuple[int, Optional[str], str, bytes]:
    c = _http()
    req = c.build_request("GET", url, headers=headers, extensions=ext or None,
                          timeout=httpx.Timeout(budget, connect=min(budget, 4.0)))
    resp = await c.send(req, stream=True)
    try:
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("location")
            if not loc:
                raise Refused("redirect_without_location")
            return resp.status_code, loc, "", b""
        ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if resp.status_code != 200:
            return resp.status_code, None, ctype, b""
        try:
            declared = int(resp.headers.get("content-length") or 0)
        except ValueError:
            declared = 0
        if whole and declared > max_bytes:
            raise Refused("too_large")
        chunks: List[bytes] = []
        size = 0
        async for chunk in resp.aiter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size > max_bytes:
                if whole:
                    raise Refused("too_large")
                break
        return 200, None, ctype, b"".join(chunks)[:max_bytes]
    finally:
        await resp.aclose()


# ── the preview image of a page ─────────────────────────────────────────────

class _Meta(HTMLParser):
    """Collects the image candidates of a page, in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.og: List[str] = []
        self.tw: List[str] = []
        self.link: List[str] = []
        self.ld: List[str] = []
        self._in_ld = False
        self._buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").strip().lower()
            val = a.get("content", "").strip()
            if not val:
                return
            if key in ("og:image", "og:image:url", "og:image:secure_url"):
                self.og.append(val)
            elif key in ("twitter:image", "twitter:image:src"):
                self.tw.append(val)
        elif tag == "link" and "image_src" in a.get("rel", "").lower().split():
            if a.get("href", "").strip():
                self.link.append(a["href"].strip())
        elif tag == "script" and a.get("type", "").strip().lower() == "application/ld+json":
            self._in_ld, self._buf = True, []

    def handle_data(self, data: str) -> None:
        if self._in_ld:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_ld:
            self._in_ld = False
            if len(self.ld) < 10:
                self.ld.append("".join(self._buf)[:200_000])


def _ld_images(node: Any, depth: int = 0) -> Iterator[str]:
    """`image` values of a JSON-LD document: a string, a list, an
    `ImageObject` (`url` / `contentUrl`), inside `@graph` or a list."""
    if depth > 6:
        return
    if isinstance(node, list):
        for n in node[:20]:
            yield from _ld_images(n, depth + 1)
    elif isinstance(node, dict):
        img = node.get("image")
        for v in (img if isinstance(img, list) else [img])[:10]:
            if isinstance(v, str):
                yield v
            elif isinstance(v, dict):
                for k in ("url", "contentUrl"):
                    if isinstance(v.get(k), str):
                        yield v[k]
        if "@graph" in node:
            yield from _ld_images(node["@graph"], depth + 1)


def _absolute(raw: str, base: str) -> Optional[str]:
    raw = (raw or "").strip()
    if not raw or raw.startswith("data:"):
        return None
    u = urljoin(base, raw)
    if not u.startswith(("http://", "https://")) or len(u) > netguard.MAX_URL_CHARS:
        return None
    try:
        netguard.parse(_clean(u))
    except netguard.BlockedURL:
        return None
    return _clean(u)


def extract(html: str, base: str) -> Optional[str]:
    """The page's preview image as an absolute http(s) URL, or None."""
    p = _Meta()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001 — broken HTML: keep what was read
        pass
    ld: List[str] = []
    for doc in p.ld:
        try:
            ld.extend(_ld_images(json.loads(doc)))
        except ValueError:
            continue
    for raw in [*p.og, *p.tw, *p.link, *ld]:
        u = _absolute(raw, base)
        if u:
            return u
    return None


async def find(url: str) -> Optional[str]:
    """The article's preview image; Refused when the page cannot be read."""
    final, ctype, body = await _get(url, PAGE_BYTES, "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5")
    if ctype and "html" not in ctype:
        raise Refused("not_html")
    # parsed off the event loop: half a megabyte of HTML is tens of milliseconds
    return await asyncio.to_thread(extract, body.decode("utf-8", errors="replace"), final)


async def fill_missing(uid: str) -> Dict[str, int]:
    """Look at the articles of this person's stories without an image:
    at most `NEWS_IMAGE_MAX_PER_RUN` (40), `CONCURRENCY` at a time, no new
    fetch after `NEWS_IMAGE_BUDGET_S` (45) seconds. Never raises."""
    todo = store.image_todo(uid, max(0, _env_i("NEWS_IMAGE_MAX_PER_RUN", 40)), RETRY_AFTER_S, MAX_TRIES,
                            time.time() - 48 * 3600)
    if not todo:
        return {"tried": 0, "found": 0}
    deadline = time.monotonic() + _env_i("NEWS_IMAGE_BUDGET_S", 45)
    sem = asyncio.Semaphore(CONCURRENCY)
    found = tried = 0

    async def one(it: Dict[str, Any]) -> None:
        nonlocal found, tried
        async with sem:
            if time.monotonic() >= deadline:
                return
            tried += 1
            try:
                img = await find(it["url"])
                outcome = "found" if img else "none"
            except Refused as e:
                img, outcome = None, str(e)
            except Exception as e:  # noqa: BLE001 — one bad page never stops the run
                img, outcome = None, type(e).__name__
            store.set_image_checked(uid, it["item_id"], img)
            if img:
                found += 1
            log.info("news image: story %s host %s %s", it["story_id"], host_of(it["url"]), outcome)

    await asyncio.gather(*(one(it) for it in todo))
    return {"tried": tried, "found": found}


# ── the proxy and its disk cache ────────────────────────────────────────────

def sniff(raw: bytes) -> Optional[str]:
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    if raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis"):
        return "image/avif"
    return None


def cache_dir() -> str:
    return os.getenv("NEWS_IMAGE_CACHE", "/data/news-images")


def _cap_bytes() -> int:
    return max(1, _env_i("NEWS_IMAGE_CACHE_MB", 300)) * 1024 * 1024


def _ttl_s() -> int:
    return max(1, _env_i("NEWS_IMAGE_TTL_DAYS", 7)) * 86400


def _key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def cached(url: str) -> Optional[Tuple[bytes, str]]:
    """A cached copy younger than the TTL (touched: the cleanup is LRU)."""
    k = _key(url)
    for ctype, ext in EXT.items():
        f = os.path.join(cache_dir(), f"{k}.{ext}")
        try:
            st = os.stat(f)
        except OSError:
            continue
        if time.time() - st.st_mtime > _ttl_s():
            return None
        try:
            with open(f, "rb") as fh:
                data = fh.read()
            os.utime(f)
        except OSError:
            return None
        return data, ctype
    return None


def _store(url: str, data: bytes, ctype: str) -> None:
    d = cache_dir()
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, f"{_key(url)}.{EXT[ctype]}")
    tmp = f"{f}.{os.getpid()}.tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, f)


_LAST_CLEAN = 0.0


def cleanup(force: bool = False) -> int:
    """Drop expired files, then the least recently used until under the cap.
    At most every 10 minutes unless `force`. Returns the files removed."""
    global _LAST_CLEAN
    if not force and time.time() - _LAST_CLEAN < 600:
        return 0
    _LAST_CLEAN = time.time()
    d = cache_dir()
    try:
        names = os.listdir(d)
    except OSError:
        return 0
    files = []
    for n in names:
        p = os.path.join(d, n)
        try:
            st = os.stat(p)
        except OSError:
            continue
        files.append((st.st_mtime, st.st_size, p))
    removed = 0
    now, total = time.time(), 0
    keep = []
    for m, size, p in files:
        if now - m > _ttl_s() or p.endswith(".tmp") and now - m > 300:
            try:
                os.remove(p)
                removed += 1
            except OSError:
                pass
        else:
            keep.append((m, size, p))
            total += size
    for m, size, p in sorted(keep):
        if total <= _cap_bytes():
            break
        try:
            os.remove(p)
            removed += 1
            total -= size
        except OSError:
            pass
    return removed


def _shrink(data: bytes, ctype: str) -> Tuple[bytes, str]:
    """At most MAX_WIDTH wide, as JPEG, when Pillow is there (it is in the
    image). An animated GIF or anything Pillow cannot read passes as it is;
    a decoded size over MAX_PIXELS is refused."""
    try:
        from PIL import Image
    except ImportError:
        return data, ctype
    try:
        im = Image.open(io.BytesIO(data))
        w, h = im.size
    except Exception:  # noqa: BLE001 — unreadable for Pillow: served unchanged
        return data, ctype
    if w * h > MAX_PIXELS:
        raise Refused("too_many_pixels")
    if w <= MAX_WIDTH or getattr(im, "is_animated", False):
        return data, ctype
    try:
        im.draft("RGB", (MAX_WIDTH, h))
        im = im.convert("RGBA") if im.mode in ("P", "LA", "PA") else im
        if im.mode in ("RGBA",):
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im.split()[-1])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        im.thumbnail((MAX_WIDTH, MAX_WIDTH * 10))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=82, optimize=True)
        return out.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 — a failed resize serves the original
        return data, ctype


_FAILED: Dict[str, float] = {}


async def image(story_id: int, url: str, article: Optional[str]) -> Tuple[bytes, str]:
    """The image bytes and type, from the cache or fetched now; Refused."""
    hit = await asyncio.to_thread(cached, url)
    if hit is not None:
        return hit
    k = _key(url)
    if time.time() - _FAILED.get(k, 0.0) < FAIL_TTL_S:
        raise Refused("recently_failed")
    ref = None
    if article:
        a = urlsplit(article)
        if a.scheme in ("http", "https") and a.netloc:
            ref = f"{a.scheme}://{a.netloc}/"
    try:
        _final, declared, body = await _get(url, IMAGE_BYTES, "image/avif,image/webp,image/*;q=0.8",
                                            referer=ref, whole=True)
        if declared and declared not in TYPES and declared not in ("image/jpg", "image/pjpeg"):
            raise Refused("not_an_image")
        ctype = sniff(body)
        if ctype is None:
            raise Refused("not_an_image")
        data, ctype = await asyncio.to_thread(_shrink, body, ctype)
    except Refused as e:
        if len(_FAILED) > 5000:
            _FAILED.clear()
        _FAILED[k] = time.time()
        log.info("news image proxy: story %s host %s %s", story_id, host_of(url), e)
        raise
    try:
        await asyncio.to_thread(_store, url, data, ctype)
        await asyncio.to_thread(cleanup)
    except OSError as e:
        log.info("news image proxy: story %s cache not written (%s)", story_id, type(e).__name__)
    return data, ctype
