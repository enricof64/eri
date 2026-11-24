"""GIF search for ERI Messaggi, proxied by brain-assist so the phone never talks to a third party.

`GET /v1/gifs/status`, `/v1/gifs/search?q=`, `/v1/gifs/trending`, `GET /v1/gifs/media/{token}`.

- Provider: `GIF_PROVIDER` (today only `klipy`) + `GIF_API_KEY` (or `GIF_API_KEY_FILE`, a 600 file: the
  same `_FILE` convention as `MATRIX_TOKEN_FILE`). Either missing -> every route answers 501
  `gifs.not_configured` and the app hides its GIF button.
- The reply carries NO provider URL. Each item has `url` / `preview_url` pointing at
  `/v1/gifs/media/<token>`; the token maps (in memory, one hour) to the file the provider named, and that
  route downloads it for the app. So the phone only ever contacts this server (same auth as every `/v1`
  route). Only `https` hosts under `GIF_MEDIA_HOSTS` (default `klipy.com,klipy.co`) are fetched, which keeps
  the media route from being turned into a general fetcher (SSRF).
- No user id, device id or IP of the person is sent to the provider (no `customer_id`); the provider sees
  this server, and the search text. Search text is not logged.
- Sponsored items (ads) have no `files` and are dropped.
"""
from __future__ import annotations

import logging
import os
import secrets
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Query, Response

from . import http
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.gifs")

router = APIRouter(prefix="/v1/gifs")

KLIPY_BASE = "https://api.klipy.com/api/v1"
TOKEN_TTL_S = 3600
TOKEN_MAX = 4000
MEDIA_MAX_BYTES = 15 * 1024 * 1024
_SIZE_RANK = ["xs", "sm", "md", "hd", "original"]
_MIME = {"gif": "image/gif", "webp": "image/webp", "mp4": "video/mp4", "webm": "video/webm", "jpg": "image/jpeg", "png": "image/png"}

# Klipy's test key allows ~100 calls/hour: identical searches are answered from memory and the
# calls that do reach the provider are counted in a sliding hour, so the budget cannot be burnt by typing.
CACHE_TTL_S = {"search": 900.0, "trending": 1800.0}
CACHE_MAX = 300
_cache: "OrderedDict[tuple, Tuple[float, Dict[str, Any]]]" = OrderedDict()
_calls: List[float] = []


def _max_calls_per_hour() -> int:
    try:
        return max(1, int(os.getenv("GIF_MAX_CALLS_PER_HOUR", "80")))
    except ValueError:
        return 80


def _spend_call() -> None:
    now = time.time()
    while _calls and _calls[0] < now - 3600:
        _calls.pop(0)
    if len(_calls) >= _max_calls_per_hour():
        raise ApiError(429, "gifs.rate", "Troppe ricerche GIF in questa ora: riprova fra qualche minuto")
    _calls.append(now)


# token -> (upstream url, mime, expires_at)
_tokens: "OrderedDict[str, Tuple[str, str, float]]" = OrderedDict()


def reset() -> None:
    _tokens.clear()
    _cache.clear()
    _calls.clear()


def _read_file(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _key() -> str:
    k = os.getenv("GIF_API_KEY", "").strip()
    if k:
        return k
    f = os.getenv("GIF_API_KEY_FILE", "").strip()
    return _read_file(f) if f else ""


def configured() -> bool:
    return os.getenv("GIF_PROVIDER", "").strip().lower() == "klipy" and bool(_key())


def _require() -> str:
    if not configured():
        raise ApiError(501, "gifs.not_configured", "GIF search is not configured on this server")
    return _key()


def _media_hosts() -> List[str]:
    raw = os.getenv("GIF_MEDIA_HOSTS", "klipy.com,klipy.co")
    return [h.strip().lower().lstrip(".") for h in raw.split(",") if h.strip()]


def host_allowed(url: str) -> bool:
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or host.replace(".", "").isdigit() or ":" in host:
        return False
    return any(host == h or host.endswith("." + h) for h in _media_hosts())


def _remember(url: str, mime: str) -> str:
    now = time.time()
    while _tokens and (len(_tokens) >= TOKEN_MAX or next(iter(_tokens.values()))[2] < now):
        _tokens.popitem(last=False)
    token = secrets.token_urlsafe(18)
    _tokens[token] = (url, mime, now + TOKEN_TTL_S)
    return token


def _walk(node: Any, path: Tuple[str, ...], out: List[Tuple[Tuple[str, ...], Dict[str, Any]]]) -> None:
    if isinstance(node, dict):
        if isinstance(node.get("url"), str):
            out.append((path, node))
        for k, v in node.items():
            if isinstance(v, (dict, list)):
                _walk(v, path + (str(k).lower(),), out)
    elif isinstance(node, list):
        for v in node:
            _walk(v, path, out)


def _fmt_of(path: Tuple[str, ...], url: str) -> Optional[str]:
    for part in reversed(path):
        if part in _MIME:
            return part
    ext = urlparse(url).path.rsplit(".", 1)[-1].lower()
    return ext if ext in _MIME else None


def _rank_of(path: Tuple[str, ...]) -> int:
    for part in path:
        if part in _SIZE_RANK:
            return _SIZE_RANK.index(part)
    return len(_SIZE_RANK) // 2


def _dim(v: Any) -> Optional[int]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v) if v > 0 else None
    return int(v) if str(v).isdigit() else None


def pick_media(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The file to send and a small preview from a provider item, or None. Tolerant on purpose: the exact
    `files` layout is read from any `{.. , "<size>": {"<format>": {"url", "width", "height"}}}` nesting."""
    cands: List[Tuple[Tuple[str, ...], Dict[str, Any]]] = []
    _walk(item.get("file") or item.get("files"), (), cands)   # Klipy sends `file`
    usable = []
    for path, d in cands:
        url = d["url"]
        fmt = _fmt_of(path, url)
        if fmt and host_allowed(url):
            usable.append((fmt, _rank_of(path), d))
    if not usable:
        return None
    for want in ("gif", "webp", "mp4"):
        pool = [u for u in usable if u[0] == want]
        if pool:
            break
    else:
        return None
    # medium-ish size for the message: the largest that is not above `md`, else the smallest available.
    md = _SIZE_RANK.index("md")
    under = [u for u in pool if u[1] <= md]
    fmt, _rank, main = max(under, key=lambda u: u[1]) if under else min(pool, key=lambda u: u[1])
    previews = [u for u in usable if u[0] in ("gif", "webp", "jpg", "png")]
    pfmt, _pr, prev = min(previews, key=lambda u: u[1]) if previews else (fmt, _rank, main)
    return {
        "main": (main["url"], _MIME[fmt]), "preview": (prev["url"], _MIME[pfmt]),
        "width": _dim(main.get("width")), "height": _dim(main.get("height")),
    }


def _shape(provider_items: List[Any]) -> List[Dict[str, Any]]:
    items = []
    for raw in provider_items:
        if not isinstance(raw, dict):
            continue
        if str(raw.get("type") or "gif").lower() in ("ad", "ads"):
            continue
        picked = pick_media(raw)
        if picked is None:
            continue  # an ad, or a file on a host we do not fetch from
        murl, mmime = picked["main"]
        purl, pmime = picked["preview"]
        items.append({
            "id": str(raw.get("id") or raw.get("slug") or ""),
            "title": str(raw.get("title") or "")[:120],
            "mime": mmime,
            "width": picked["width"], "height": picked["height"],
            "url": f"/v1/gifs/media/{_remember(murl, mmime)}",
            "preview_url": f"/v1/gifs/media/{_remember(purl, pmime)}",
        })
    return items


async def _call(kind: str, params: Dict[str, Any]) -> Dict[str, Any]:
    key = _require()
    ck = (kind, str(params.get("q", "")).strip().lower(), params.get("per_page"), params.get("page"))
    hit = _cache.get(ck)
    now = time.time()
    if hit is not None and hit[0] > now:
        _cache.move_to_end(ck)
        return hit[1]
    _spend_call()
    out = await _call_provider(kind, params, key)
    while len(_cache) >= CACHE_MAX:
        _cache.popitem(last=False)
    _cache[ck] = (now + CACHE_TTL_S.get(kind, 600.0), out)
    return out


async def _call_provider(kind: str, params: Dict[str, Any], key: str) -> Dict[str, Any]:
    params = dict(params)
    params["rating"] = os.getenv("GIF_RATING", "pg-13")
    try:
        r = await http.client().get(f"{KLIPY_BASE}/{key}/gifs/{kind}", params=params, timeout=10.0)
    except Exception as e:  # noqa: BLE001 - network error: do not leak the key in the message
        log.warning("gifs upstream error: %s", type(e).__name__)
        raise ApiError(502, "gifs.upstream", "GIF provider unreachable")
    if r.status_code != 200:
        log.warning("gifs upstream status %s", r.status_code)
        raise ApiError(502, "gifs.upstream", "GIF provider refused the request")
    try:
        body = r.json()
    except ValueError:
        raise ApiError(502, "gifs.upstream", "GIF provider sent an unreadable answer")
    data = body.get("data") if isinstance(body, dict) else None
    rows = data.get("data") if isinstance(data, dict) else data
    has_next = bool(data.get("has_next")) if isinstance(data, dict) else False
    return {"items": _shape(rows if isinstance(rows, list) else []), "has_next": has_next}


@router.get("/status")
async def gifs_status(p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    _require()
    return {"enabled": True, "provider": "klipy"}


@router.get("/search")
async def gifs_search(q: str = Query(..., min_length=1, max_length=50), limit: int = Query(24, ge=8, le=50),
                      page: int = Query(1, ge=1, le=20), p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    return await _call("search", {"q": q.strip(), "per_page": limit, "page": page})


@router.get("/trending")
async def gifs_trending(limit: int = Query(24, ge=8, le=50), page: int = Query(1, ge=1, le=20),
                        p: Principal = Depends(require_principal)) -> Dict[str, Any]:
    return await _call("trending", {"per_page": limit, "page": page})


@router.get("/media/{token}")
async def gifs_media(token: str, p: Principal = Depends(require_principal)) -> Response:
    _require()
    hit = _tokens.get(token)
    if hit is None or hit[2] < time.time():
        raise ApiError(404, "gifs.expired", "this GIF link expired: search again")
    url, mime, _exp = hit
    if not host_allowed(url):
        raise ApiError(404, "gifs.expired", "this GIF link expired: search again")
    try:
        r = await http.client().get(url, timeout=15.0)
    except Exception as e:  # noqa: BLE001
        log.warning("gifs media error: %s", type(e).__name__)
        raise ApiError(502, "gifs.upstream", "GIF file unreachable")
    if r.status_code != 200 or len(r.content) > MEDIA_MAX_BYTES:
        raise ApiError(502, "gifs.upstream", "GIF file refused or too large")
    return Response(content=r.content, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})
