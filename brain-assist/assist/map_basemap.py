# SPDX-License-Identifier: AGPL-3.0-only
"""Basemap of the dashboard Map tab: the self-hosted tiles by default, or an external provider.

The Map tab draws a heatmap of the person's GPS points. Under it there can be a basemap, and WHO serves it
decides what leaks: every pan and zoom tells the tile server the area being looked at. Four kinds:

- `none`      no basemap (the tab's original, privacy-maximal behaviour);
- `self`      the Protomaps vector tiles of this installation (`MAP_TILES_URL`, SPEC section 102), through the
              identity-free route `/v1/map/tiles` of `maptiles.py`;
- `raster_url`  an XYZ template of an external provider (`{z}/{x}/{y}`, optional `{s}`, `{key}`);
- `style_url`   a MapLibre style JSON of an external provider (vector, with key).

External providers are set by an ADMINISTRATOR, from the dashboard session only (never with a token), and are
fetched ONLY by this server: the browser asks `/v1/map/basemap/tile/...` / `/style` / `/p/...` on its own
origin, so the provider's key never reaches the page, the page's CSP stays `'self'`, and the provider sees this
server's address instead of the person's. The key is sealed (Fernet bound to `map-provider`) and never returned.
Every request goes through the SSRF guard (`netguard.vet`, public addresses only, no allow-list, the connection
pinned to the vetted address, redirects never followed), to the configured host and no other, with a size and a
time cap, and a content-type allow-list. Error text never carries the URL (httpx puts `?key=` there).

A person picks `none`, `self` or `provider` (the one the administrator approved) for themself; the
administrator also sets the default for people who did not choose and whether people may choose at all.

Routes (all authenticated, same-origin from the dashboard):
  GET  /v1/map/basemap                  effective basemap of the caller + choices (+ the provider form for an admin)
  PUT  /v1/map/basemap/me               the caller's choice
  PUT  /v1/map/basemap/provider         admin, web only: provider, key, attribution, default, may-people-choose
  DELETE /v1/map/basemap/provider       admin, web only
  POST /v1/map/basemap/test             admin, web only: load a sample tile / the style through the saved provider
  GET  /v1/map/basemap/tile/{z}/{x}/{y} raster provider tile (z <= max zoom)
  GET  /v1/map/basemap/style            style provider: the style JSON, same-host URLs rewritten to /p/
  GET  /v1/map/basemap/p/{path}         style provider: a resource of the style (tiles, glyphs, sprite, TileJSON)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import authz, http
from .auth import Principal, require_principal
from .errors import ApiError
from .mcp_client import crypto, netguard

log = logging.getLogger("brain-assist.map_basemap")
router = APIRouter()

KINDS = ("raster_url", "style_url")
MODES = ("none", "self", "provider")
PLACEHOLDERS = {"z", "x", "y", "s", "key", "r"}
MAX_URL = 1000
MAX_ZOOM_LIMIT = 22
TILE_CAP = 2 * 1024 * 1024          # bytes, like the self-hosted route
JSON_CAP = 2 * 1024 * 1024
TIMEOUT_S = 6.0
SAMPLE = (5, 16, 11)                # the test tile: z/x/y over Europe, no personal location
KEY_PARAM_RX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")
ATTR_BAD = re.compile(r"[<>\x00-\x1f\x7f]")
PRESERVED = ("image/", "application/json", "text/json", "application/x-protobuf", "application/octet-stream",
             "application/vnd.mapbox-vector-tile", "application/vnd.maplibre-vector-tile")
RASTER_TYPES = ("image/png", "image/jpeg", "image/webp", "image/avif", "image/gif")
_LOCK = asyncio.Lock()
_SELF_OK: Tuple[float, bool] = (0.0, False)


def _path() -> str:
    return os.getenv("MAP_BASEMAP_STORE", "/data/map_basemap.json")


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("map basemap store unreadable: %s", _path())
        return {}


def _save(d: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ── validation (pure) ───────────────────────────────────────────────────────

def check_template(url: str, kind: str) -> str:
    """The URL as stored, or ApiError. https only; known placeholders only; `{s}` only in the leftmost label of
    the host; `{z}/{x}/{y}` exactly once each for a raster template and never for a style URL. The HOST is
    checked against the network separately (`vet`)."""
    u = (url or "").strip()
    if not u or len(u) > MAX_URL:
        raise ApiError(422, "map.bad_url", "the URL is empty or too long")
    if kind not in KINDS:
        raise ApiError(422, "map.bad_kind", "unknown provider kind")
    if re.search(r"[\s\x00-\x1f\x7f]", u):
        raise ApiError(422, "map.bad_url", "the URL contains spaces or control characters")
    names = re.findall(r"\{([^{}]*)\}", u)
    stripped = re.sub(r"\{[^{}]*\}", "", u)
    if "{" in stripped or "}" in stripped:
        raise ApiError(422, "map.bad_placeholder", "unbalanced braces in the URL")
    for n in names:
        if n not in PLACEHOLDERS:
            raise ApiError(422, "map.bad_placeholder", f"unknown placeholder {{{n}}}: use only {{z}} {{x}} {{y}} {{s}} {{key}} {{r}}")
    if not u.lower().startswith("https://"):
        raise ApiError(422, "map.https_only", "only https URLs are accepted for an external provider")
    rest = u[len("https://"):]
    authority = re.split(r"[/?#]", rest, 1)[0]
    if "@" in authority:
        raise ApiError(422, "map.bad_url", "credentials in the URL are not allowed (use the key field)")
    if "{" in authority and (authority.count("{") > 1 or not authority.startswith("{s}.")):
        raise ApiError(422, "map.bad_placeholder", "placeholders are only allowed in the path and query, and {s} as the first host label")
    if "#" in u:
        raise ApiError(422, "map.bad_url", "fragments are not allowed")
    if kind == "raster_url":
        for p in ("z", "x", "y"):
            if names.count(p) != 1:
                raise ApiError(422, "map.bad_placeholder", f"a raster template needs {{{p}}} exactly once")
    elif any(n in ("z", "x", "y", "s", "r") for n in names):
        raise ApiError(422, "map.bad_placeholder", "a style URL takes no {z}/{x}/{y}/{s}/{r}; only {key}")
    return u


def check_attribution(text: str) -> str:
    a = " ".join((text or "").split())
    if not a:
        raise ApiError(422, "map.attribution_required", "the provider's attribution text is required (it is shown on the map)")
    if len(a) > 200 or ATTR_BAD.search(a):
        raise ApiError(422, "map.bad_attribution", "attribution: plain text up to 200 characters")
    return a


def _host_of(template: str) -> str:
    return (urlsplit(template.replace("{s}", "a")).hostname or "").lower()


def expand(template: str, z: int, x: int, y: int, key: str = "") -> str:
    """The template with the tile numbers, `{s}` = a, `{r}` = nothing and `{key}` URL-quoted."""
    return (template.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
            .replace("{s}", "a").replace("{r}", "").replace("{key}", quote(key, safe="")))


# ── the guarded fetch ───────────────────────────────────────────────────────

async def vet_host(template: str) -> None:
    """The provider's host resolves to public addresses only."""
    try:
        await netguard.vet(expand(template, 0, 0, 0, "k"), allowlist=False)
    except netguard.BlockedURL:
        raise ApiError(422, "map.private_address", "the provider's host is not a public address (or does not resolve)")


async def _fetch(url: str, cap: int) -> Tuple[int, str, bytes]:
    """GET `url` through the SSRF guard: pinned to the vetted address, no redirect followed, bounded in size and
    time. Returns (status, content-type, body). Never raises with the URL in the text."""
    try:
        target = await netguard.vet(url, allowlist=False)
    except netguard.BlockedURL:
        raise ApiError(403, "map.blocked", "the provider's address is not allowed")
    pinned, extra, ext = target.pinned()
    try:
        async with asyncio.timeout(TIMEOUT_S):
            req = http.client().build_request("GET", pinned, headers={"User-Agent": "eri-map-proxy", "Accept": "*/*", **extra},
                                              extensions=ext, timeout=httpx.Timeout(TIMEOUT_S, connect=4.0))
            resp = await http.client().send(req, stream=True)
            try:
                if resp.is_redirect:
                    return 502, "", b""
                body, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > cap:
                        raise ApiError(502, "map.too_large", "the provider's answer exceeds the size limit")
                    body.append(chunk)
                return resp.status_code, resp.headers.get("content-type", "").split(";")[0].strip().lower(), b"".join(body)
            finally:
                await resp.aclose()
    except ApiError:
        raise
    except Exception as e:   # noqa: BLE001 - httpx text can carry the URL (and its key): the class name only
        raise ApiError(502, "map.upstream_error", f"provider unreachable ({type(e).__name__})")


def _provider() -> Optional[Dict[str, Any]]:
    p = _load().get("provider")
    return p if isinstance(p, dict) and p.get("kind") in KINDS and p.get("url") else None


def _key(p: Dict[str, Any]) -> str:
    if not p.get("key_enc"):
        return ""
    try:
        return crypto.decrypt_bound(p["key_enc"], "map-provider") or ""
    except crypto.SecretError:
        log.error("map provider key cannot be decrypted")
        raise ApiError(500, "map.key_unreadable", "the stored key cannot be read; set it again")


def _with_key(url: str, p: Dict[str, Any]) -> str:
    """`url` with the key appended as the provider's query parameter, unless the template already carried it."""
    k = _key(p)
    if not k or "{key}" in p["url"]:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}{urlencode({p.get('key_param') or 'key': k})}"


# ── self-hosted availability ────────────────────────────────────────────────

async def self_available() -> bool:
    """The self-hosted tile route answers (tile 0/0/0 of `MAP_TILES_URL`); cached 30 s."""
    global _SELF_OK
    now = time.monotonic()
    if now - _SELF_OK[0] < 30:
        return _SELF_OK[1]
    up = (os.getenv("MAP_TILES_URL") or "").strip()
    ok = False
    if up:
        try:
            r = await http.client().get(up.replace("{z}", "0").replace("{x}", "0").replace("{y}", "0"), timeout=3)
            ok = r.status_code in (200, 204)
        except Exception:   # noqa: BLE001
            ok = False
    _SELF_OK = (now, ok)
    return ok


def reset() -> None:
    global _SELF_OK
    _SELF_OK = (0.0, False)


# ── effective choice ────────────────────────────────────────────────────────

def _prefs(d: Dict[str, Any]) -> Dict[str, Any]:
    p = d.get("prefs") if isinstance(d.get("prefs"), dict) else {}
    return {"default_mode": p.get("default_mode") if p.get("default_mode") in MODES else "self",
            "allow_person_choice": p.get("allow_person_choice") is not False}


def effective_mode(d: Dict[str, Any], uid: str, provider: bool, self_ok: bool) -> Tuple[str, Optional[str]]:
    """(mode, why-not): the person's choice when allowed, else the default; a choice that cannot be served
    falls back (provider -> self -> none) and says why."""
    pr = _prefs(d)
    mine = (d.get("people") or {}).get(uid)
    mode = mine if (pr["allow_person_choice"] and mine in MODES) else pr["default_mode"]
    why = None
    if mode == "provider" and not provider:
        mode, why = "self", "provider_missing"
    if mode == "self" and not self_ok:
        mode, why = "none", why or "self_unavailable"
    return mode, why


def public_provider(p: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """What a person may see of the provider: no URL, no key, no host."""
    if not p:
        return None
    return {"kind": p["kind"], "label": p.get("label") or "", "attribution": p.get("attribution") or "",
            "max_zoom": int(p.get("max_zoom") or 19)}


def admin_provider(p: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The administrator's form: the template (it is not secret) and whether a key is set, never the key."""
    if not p:
        return None
    return {**public_provider(p), "url": p["url"], "has_key": bool(p.get("key_enc")),
            "key_param": p.get("key_param") or "key"}


def _is_web(p: Principal) -> bool:
    return not p.unrestricted and p.token_name == f"web:{p.user_id}"


async def _admin_web(p: Principal) -> None:
    if not _is_web(p):
        raise ApiError(403, "map.web_only", "the map provider can only be changed from the dashboard, not with a token")
    if not await authz.is_admin(p):
        raise ApiError(403, "map.admin_only", "only an administrator sets the map provider")


# ── routes ──────────────────────────────────────────────────────────────────

@router.get("/v1/map/basemap")
async def get_basemap(p: Principal = Depends(require_principal)):
    d = _load()
    prov = _provider()
    ok = await self_available()
    mode, why = effective_mode(d, p.user_id, bool(prov), ok)
    pr = _prefs(d)
    out: Dict[str, Any] = {
        "mode": mode, "fallback": why, "choice": (d.get("people") or {}).get(p.user_id),
        "self_available": ok, "provider": public_provider(prov), **pr,
        "choices": [m for m in MODES if (m != "provider" or prov)] if pr["allow_person_choice"] else [],
    }
    if await authz.is_admin(p) and _is_web(p):
        out["admin"] = {"provider": admin_provider(prov)}
    return Response(content=json.dumps(out), media_type="application/json", headers={"Cache-Control": "no-store"})


class MeIn(BaseModel):
    mode: Optional[str] = Field(None, description="none | self | provider; null = follow the default")


@router.put("/v1/map/basemap/me")
async def put_me(req: MeIn, p: Principal = Depends(require_principal)):
    if req.mode is not None and req.mode not in MODES:
        raise ApiError(422, "map.bad_mode", "mode must be none, self or provider")
    async with _LOCK:
        d = _load()
        if not _prefs(d)["allow_person_choice"]:
            raise ApiError(403, "map.choice_locked", "the administrator fixed the basemap for everybody")
        if req.mode == "provider" and not _provider():
            raise ApiError(409, "map.no_provider", "no external provider is configured")
        people = d.setdefault("people", {})
        if req.mode is None:
            people.pop(p.user_id, None)
        else:
            people[p.user_id] = req.mode
        _save(d)
    return await get_basemap(p)


class ProviderIn(BaseModel):
    kind: str
    url: str = Field(max_length=MAX_URL)
    key: Optional[str] = Field(None, max_length=400, repr=False, description="omitted/null = keep the stored key; '' = remove it")
    key_param: str = Field("key", max_length=32)
    attribution: str = Field(max_length=300)
    label: str = Field("", max_length=60)
    max_zoom: int = Field(19, ge=1, le=MAX_ZOOM_LIMIT)
    default_mode: Optional[str] = None
    allow_person_choice: Optional[bool] = None


@router.put("/v1/map/basemap/provider")
async def put_provider(req: ProviderIn, p: Principal = Depends(require_principal)):
    await _admin_web(p)
    url = check_template(req.url, req.kind)
    attribution = check_attribution(req.attribution)
    if not KEY_PARAM_RX.match(req.key_param):
        raise ApiError(422, "map.bad_key_param", "the key parameter name is not valid")
    if req.default_mode is not None and req.default_mode not in MODES:
        raise ApiError(422, "map.bad_mode", "default_mode must be none, self or provider")
    key = req.key.strip() if isinstance(req.key, str) else req.key
    if key and re.search(r"[\s\x00-\x1f]", key):
        raise ApiError(422, "map.bad_key", "the key contains spaces or control characters")
    await vet_host(url)
    async with _LOCK:
        d = _load()
        old = d.get("provider") if isinstance(d.get("provider"), dict) else {}
        key_enc = old.get("key_enc", "") if key is None else ""
        if key:
            if not crypto.available():
                raise ApiError(503, "map.no_encryption_key", "no encryption key is configured on the server; the key cannot be stored")
            key_enc = crypto.encrypt_bound(key, "map-provider")
        if "{key}" in url and not key_enc:
            raise ApiError(422, "map.key_required", "the URL contains {key} but no key is set")
        d["provider"] = {"kind": req.kind, "url": url, "key_enc": key_enc, "key_param": req.key_param,
                         "attribution": attribution, "label": " ".join(req.label.split()), "max_zoom": req.max_zoom,
                         "updated_by": p.user_id, "updated": int(time.time())}
        pr = d.setdefault("prefs", {})
        if req.default_mode is not None:
            pr["default_mode"] = req.default_mode
        if req.allow_person_choice is not None:
            pr["allow_person_choice"] = req.allow_person_choice
        _save(d)
    log.info("map provider set by %s (kind %s)", p.user_id, req.kind)   # never the URL or the key
    return await get_basemap(p)


class PrefsIn(BaseModel):
    default_mode: Optional[str] = None
    allow_person_choice: Optional[bool] = None


@router.put("/v1/map/basemap/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    await _admin_web(p)
    if req.default_mode is not None and req.default_mode not in MODES:
        raise ApiError(422, "map.bad_mode", "default_mode must be none, self or provider")
    async with _LOCK:
        d = _load()
        if req.default_mode == "provider" and not _provider():
            raise ApiError(409, "map.no_provider", "no external provider is configured")
        pr = d.setdefault("prefs", {})
        if req.default_mode is not None:
            pr["default_mode"] = req.default_mode
        if req.allow_person_choice is not None:
            pr["allow_person_choice"] = req.allow_person_choice
        _save(d)
    return await get_basemap(p)


@router.delete("/v1/map/basemap/provider")
async def delete_provider(p: Principal = Depends(require_principal)):
    await _admin_web(p)
    async with _LOCK:
        d = _load()
        d.pop("provider", None)
        if (d.get("prefs") or {}).get("default_mode") == "provider":
            d["prefs"]["default_mode"] = "self"
        d["people"] = {u: m for u, m in (d.get("people") or {}).items() if m != "provider"}
        _save(d)
    return await get_basemap(p)


@router.post("/v1/map/basemap/test")
async def test_provider(p: Principal = Depends(require_principal)):
    """Load a sample tile (raster) or the style (style_url) through the SAVED provider; the answer says how it went
    and never contains the URL or the key."""
    await _admin_web(p)
    prov = _provider()
    if not prov:
        raise ApiError(409, "map.no_provider", "no external provider is configured")
    try:
        if prov["kind"] == "raster_url":
            status, ctype, body = await _fetch(_with_key(expand(prov["url"], *SAMPLE, key=_key(prov)), prov), TILE_CAP)
            ok = status == 200 and ctype in RASTER_TYPES and len(body) > 0
            return {"ok": ok, "status": status, "content_type": ctype, "bytes": len(body),
                    "error": None if ok else ("map.not_an_image" if status == 200 else f"map.http_{status}")}
        status, ctype, body = await _fetch(_with_key(expand(prov["url"], 0, 0, 0, key=_key(prov)), prov), JSON_CAP)
        st = json.loads(body) if status == 200 else None
        ok = isinstance(st, dict) and st.get("version") == 8 and isinstance(st.get("layers"), list)
        return {"ok": ok, "status": status, "content_type": ctype, "bytes": len(body),
                "error": None if ok else ("map.not_a_style" if status == 200 else f"map.http_{status}")}
    except ApiError as e:
        return {"ok": False, "status": e.status_code, "content_type": "", "bytes": 0, "error": e.code}
    except ValueError:
        return {"ok": False, "status": 200, "content_type": "", "bytes": 0, "error": "map.not_a_style"}


def _need(kind: str) -> Dict[str, Any]:
    prov = _provider()
    if not prov or prov["kind"] != kind:
        raise ApiError(404, "map.no_provider", "no such provider configured")
    return prov


_CACHE = {"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"}


@router.get("/v1/map/basemap/tile/{z}/{x}/{y}")
async def raster_tile(z: int, x: int, y: int, p: Principal = Depends(require_principal)):
    prov = _need("raster_url")
    if not (0 <= z <= min(int(prov.get("max_zoom") or 19), MAX_ZOOM_LIMIT)) or not (0 <= x < 2 ** z and 0 <= y < 2 ** z):
        raise ApiError(404, "map.out_of_range", "tile out of range")
    status, ctype, body = await _fetch(_with_key(expand(prov["url"], z, x, y, key=_key(prov)), prov), TILE_CAP)
    if status in (204, 404):
        return Response(status_code=204)
    if status != 200:
        raise ApiError(502, "map.upstream_error", f"provider answered {status}")
    if ctype not in RASTER_TYPES:
        raise ApiError(502, "map.not_an_image", "the provider did not answer with an image")
    return Response(content=body, media_type=ctype, headers=_CACHE)


def rewrite_style(doc: Any, host: str, prefix: str, key_param: str) -> Any:
    """Every string that is an https URL on `host` becomes `prefix + path (+ query without the key)`: the page
    then asks THIS server for tiles, glyphs, sprites and TileJSON. Other hosts are left as they are (the page's
    CSP refuses them: a style that wants a second host does not load, which is the safe failure)."""
    def one(s: str) -> str:
        parts = urlsplit(s)
        if parts.scheme != "https" or (parts.hostname or "").lower() != host or parts.port not in (None, 443):
            return s
        q = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != key_param]
        # keep the braces of {z}/{x}/{y}/{fontstack}/{range} readable for the renderer
        qs = "&".join(f"{k}={v}" if v else k for k, v in q)
        return prefix + parts.path + (f"?{qs}" if qs else "")

    def walk(v: Any) -> Any:
        if isinstance(v, str):
            return one(v)
        if isinstance(v, list):
            return [walk(i) for i in v]
        if isinstance(v, dict):
            return {k: walk(i) for k, i in v.items()}
        return v
    return walk(doc)


def _prefix() -> str:
    return (os.getenv("MAP_BASEMAP_PUBLIC_PREFIX", "/assist").rstrip("/")) + "/v1/map/basemap/p"


@router.get("/v1/map/basemap/style")
async def style(p: Principal = Depends(require_principal)):
    prov = _need("style_url")
    status, ctype, body = await _fetch(_with_key(expand(prov["url"], 0, 0, 0, key=_key(prov)), prov), JSON_CAP)
    if status != 200:
        raise ApiError(502, "map.upstream_error", f"provider answered {status}")
    try:
        doc = json.loads(body)
    except ValueError:
        raise ApiError(502, "map.not_a_style", "the provider did not answer with a style")
    if not isinstance(doc, dict) or doc.get("version") != 8:
        raise ApiError(502, "map.not_a_style", "the provider did not answer with a style")
    out = rewrite_style(doc, _host_of(prov["url"]), _prefix(), prov.get("key_param") or "key")
    return Response(content=json.dumps(out), media_type="application/json", headers=_CACHE | {"Cache-Control": "private, max-age=600"})


@router.get("/v1/map/basemap/p/{path:path}")
async def resource(path: str, request: Request, p: Principal = Depends(require_principal)):
    """A resource of the style provider, on its configured host ONLY (the host is not a parameter)."""
    prov = _need("style_url")
    if ".." in path.split("/") or "\\" in path or "//" in path or path.startswith("/") or len(path) > 400 or len(request.url.query) > 1000:
        raise ApiError(400, "map.bad_path", "bad resource path")
    key_param = prov.get("key_param") or "key"
    q = [(k, v) for k, v in parse_qsl(request.url.query, keep_blank_values=True) if k != key_param]
    url = f"https://{_host_of(prov['url'])}/{quote(path, safe='/%:@!$&()*+,;=-._~')}"
    if q:
        url += "?" + urlencode(q)
    status, ctype, body = await _fetch(_with_key(url, {**prov, "url": url}), TILE_CAP)
    if status in (204, 404):
        return Response(status_code=204 if status == 204 else 404)
    if status != 200:
        raise ApiError(502, "map.upstream_error", f"provider answered {status}")
    if not ctype.startswith(PRESERVED) or ctype.startswith("image/svg"):
        raise ApiError(502, "map.bad_content_type", "the provider answered with a type that is not served")
    if ctype in ("application/json", "text/json"):
        try:
            body = json.dumps(rewrite_style(json.loads(body), _host_of(prov["url"]), _prefix(), key_param)).encode()
        except ValueError:
            raise ApiError(502, "map.bad_json", "the provider's JSON is not valid")
    return Response(content=body, media_type=ctype, headers=_CACHE)
