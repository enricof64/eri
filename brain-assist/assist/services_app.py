# SPDX-License-Identifier: MPL-2.0
"""Client for the app's «services» sections (2026-10-07): Finance (Wealthfolio),
Health (Open-Wearables), Wiki (SiYuan, read-only), Weather (Open-Meteo).

Same rule as `brain_app.py`: every function receives a `user_id` ALREADY
checked with `principal.ensure()`. The services' credentials stay here:
they are read from eri-brain-api's connector registry (internal route, service token)
and never reach the phone.

Everything read-only: no function in this module writes to Wealthfolio
or SiYuan.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import date, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx

from . import http
from .brain import _m, _req
from .config import agent_user_ids
from .errors import ApiError
from . import instance as _inst


# ── Connector registry (plaintext credentials, server side only) ───────────
_CONN: Dict[str, Tuple[float, dict]] = {}
CONN_TTL = 600.0


async def _connection(service: str) -> dict:
    hit = _CONN.get(service)
    if hit and hit[0] > time.time():
        return hit[1]
    d = await _req("GET", _m(f"/v1/internal/connections/{service}"), timeout=10)
    _CONN[service] = (time.time() + CONN_TTL, d if isinstance(d, dict) else {})
    return _CONN[service][1]


def reset_cache() -> None:
    _CONN.clear()
    _WF_COOKIE.clear()
    _HISTORY.clear()
    _OWNERS.update({"exp": 0.0, "map": {}})


def _upstream(name: str, e: Exception) -> ApiError:
    if isinstance(e, httpx.TimeoutException):
        return ApiError(504, "upstream.timeout", f"{name}: timeout")
    return ApiError(502, "upstream.unreachable", f"{name}: {type(e).__name__}")


# ── Finanza ─────────────────────────────────────────────────────────────────
def wrapper_off() -> bool:
    """`FINANCE_WEALTHFOLIO_ENABLED=0`: the wrapper source is switched off (same switch as the finance service). Nothing in this
    module then contacts it, and the «classic» finance section says why instead of calling a service that is not there."""
    return (os.environ.get("FINANCE_WEALTHFOLIO_ENABLED") or "").strip().lower() in ("0", "false", "no", "off")


def _off_error() -> ApiError:
    return ApiError(404, "finance.source_off", "The classic finance section read an external portfolio source that is switched "
                                               "off (FINANCE_WEALTHFOLIO_ENABLED=0): use the Finance screens, which read ERI Finance")


async def finance_overview(user_id: str) -> dict:
    """Patrimonio e conti dal vivo (eri-brain-api `/v1/finance/overview`)."""
    if wrapper_off():
        raise _off_error()
    try:
        return await _req("GET", _m("/v1/finance/overview"), params={"user_id": user_id}, timeout=30)
    except ApiError as e:
        if e.status_code == 404:
            raise ApiError(404, "finance.not_configured",
                           f"Wealthfolio is not configured for '{user_id}'")
        raise


_WF_COOKIE: Dict[str, Tuple[float, str]] = {}
_HISTORY: Dict[Tuple[str, int], Tuple[float, dict]] = {}
HISTORY_TTL = 900.0      # Wealthfolio valuta a fine giornata: 15 min bastano


async def _wf_conf(user_id: str) -> Tuple[str, str]:
    if wrapper_off():
        raise _off_error()
    d = await _connection("wealthfolio")
    c = (d.get("users") or {}).get(user_id) or {}
    if not (c.get("url") and c.get("password")):
        raise ApiError(404, "finance.not_configured", f"Wealthfolio is not configured for '{user_id}'")
    return c["url"].rstrip("/"), c["password"]


async def _wf_get(user_id: str, path: str, params: Optional[dict] = None) -> Any:
    url, pwd = await _wf_conf(user_id)
    c = http.client()
    for attempt in (0, 1):
        hit = _WF_COOKIE.get(user_id)
        if not hit or hit[0] < time.time() or attempt:
            try:
                r = await c.post(f"{url}/api/v1/auth/login", json={"password": pwd}, timeout=15)
            except httpx.HTTPError as e:
                raise _upstream("Wealthfolio", e)
            if r.status_code >= 400:
                raise ApiError(502, "upstream.error", f"Wealthfolio login HTTP {r.status_code}")
            cookie = (r.headers.get("set-cookie") or "").split(";", 1)[0]
            _WF_COOKIE[user_id] = (time.time() + 3000, cookie)
        try:
            r = await c.get(f"{url}{path}", params=params or {}, timeout=20,
                            headers={"Cookie": _WF_COOKIE[user_id][1], "Accept": "application/json"})
        except httpx.HTTPError as e:
            raise _upstream("Wealthfolio", e)
        if r.status_code == 401 and not attempt:
            continue                       # session expired: a new login, once
        if r.status_code >= 400:
            raise ApiError(502, "upstream.error", f"Wealthfolio HTTP {r.status_code}")
        return r.json()
    raise ApiError(502, "upstream.error", "Wealthfolio: login refused")


def _downsample(points: List[dict], max_points: int) -> List[dict]:
    if len(points) <= max_points:
        return points
    # distinct indices, first and LAST always included: the last is today's data
    step = (len(points) - 1) / float(max_points - 1)
    idx = sorted({int(round(i * step)) for i in range(max_points)} | {len(points) - 1})
    return [points[i] for i in idx]


def net_worth_series(histories: Iterable[List[dict]], start: str) -> List[dict]:
    """Sum by date of the account valuations, in base currency.

    An account without a valuation on a given day is worth the same as its last one (carry
    forward): Wealthfolio does not value all accounts every day, and summing
    only those present would make the total collapse on the «empty» days.
    """
    per_acct: List[Dict[str, float]] = []
    days: set = set()
    for h in histories:
        m: Dict[str, float] = {}
        for v in h or []:
            d = (v.get("valuationDate") or "")[:10]
            if not d:
                continue
            fx = float(v.get("fxRateToBase") or 1.0)
            m[d] = float(v.get("totalValue") or 0.0) * fx
        if m:
            per_acct.append(m)
            days.update(m)
    if not per_acct:
        return []
    out = []
    last = [None] * len(per_acct)
    for d in sorted(days):
        for i, m in enumerate(per_acct):
            if d in m:
                last[i] = m[d]
        if d >= start:
            out.append({"date": d, "value": round(sum(x for x in last if x is not None), 2)})
    return out


async def finance_history(user_id: str, days: int, account_ids: List[str]) -> dict:
    key = (user_id, days)
    hit = _HISTORY.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    start = (date.today() - timedelta(days=days)).isoformat()
    # The carry forward needs the value BEFORE the start: the
    # whole history of every account is requested (a few KB) and cut afterwards.
    sem = asyncio.Semaphore(4)

    async def one(aid: str):
        async with sem:
            return await _wf_get(user_id, "/api/v1/valuations/history", {"accountId": aid})
    res = await asyncio.gather(*(one(a) for a in account_ids), return_exceptions=True)
    ok = [r for r in res if isinstance(r, list)]
    if account_ids and not ok:
        err = next((r for r in res if isinstance(r, ApiError)), None)
        raise err or ApiError(502, "upstream.error", "Wealthfolio: no history")
    series = _downsample(net_worth_series(ok, start), 120)
    out = {"days": days, "points": series, "accounts_missing": len(res) - len(ok)}
    _HISTORY[key] = (time.time() + HISTORY_TTL, out)
    return out


def change_over(points: List[dict], days: int) -> Optional[dict]:
    """Change between the last point and the one `days` days earlier (or the first)."""
    if len(points) < 2:
        return None
    last = points[-1]
    target = (date.fromisoformat(last["date"]) - timedelta(days=days)).isoformat()
    base = next((p for p in reversed(points) if p["date"] <= target), points[0])
    delta = last["value"] - base["value"]
    pct = (delta / abs(base["value"]) * 100.0) if base["value"] else None
    return {"since": base["date"], "delta": round(delta, 2),
            "pct": round(pct, 2) if pct is not None else None}


# ── Salute ──────────────────────────────────────────────────────────────────
async def health_scores(user_id: str, limit: int) -> dict:
    try:
        return await _req("GET", _m("/v1/health/wearables"), timeout=30,
                          params={"user_id": user_id, "limit": limit})
    except ApiError as e:
        if e.status_code == 404:
            raise ApiError(404, "health.not_configured",
                           f"Open-Wearables is not configured for '{user_id}'")
        raise


# ── Wiki (SiYuan, sola lettura) ─────────────────────────────────────────────
_OWNERS: Dict[str, Any] = {"exp": 0.0, "map": {}}


def siyuan_source_on() -> bool:
    """`WIKI_SIYUAN_SOURCE` (default on). `off` once the pages live in the native wiki: the read-only SiYuan
    source then advertises nothing (no notebooks, no hits) and never calls SiYuan. Unset it to roll back."""
    return os.getenv("WIKI_SIYUAN_SOURCE", "on").strip().lower() not in ("off", "0", "false", "no")


SIYUAN_ID = re.compile(r"^\d{14}-[a-z0-9]{7}$")


async def _siyuan() -> Tuple[str, str]:
    d = await _connection("siyuan")
    c = d.get("config") or {}
    if not (c.get("url") and c.get("token")):
        raise ApiError(404, "wiki.not_configured", "SiYuan is not configured")
    return c["url"].rstrip("/"), c["token"]


async def _sy(path: str, body: dict, timeout: float = 15) -> Any:
    url, tok = await _siyuan()
    try:
        r = await http.client().post(f"{url}{path}", json=body, timeout=timeout,
                                     headers={"Authorization": f"Token {tok}"})
    except httpx.HTTPError as e:
        raise _upstream("SiYuan", e)
    if r.status_code >= 400:
        raise ApiError(502, "upstream.error", f"SiYuan HTTP {r.status_code}")
    d = r.json()
    if d.get("code", 0) != 0:
        raise ApiError(502, "upstream.error", f"SiYuan: {str(d.get('msg'))[:120]}")
    return d.get("data")


async def notebook_owners() -> Dict[str, Optional[str]]:
    """taccuino → proprietario (registro di eri-brain-api); cache 5 min."""
    if _OWNERS["exp"] > time.time():
        return _OWNERS["map"]
    d = await _req("GET", _m("/v1/siyuan/notebooks"), timeout=15)
    _OWNERS["map"] = {n.get("id"): n.get("owner_id") for n in (d.get("notebooks") or []) if n.get("id")}
    _OWNERS["names"] = {n.get("id"): n.get("name") for n in (d.get("notebooks") or []) if n.get("id")}
    _OWNERS["exp"] = time.time() + 300
    return _OWNERS["map"]


def notebook_visible(owner: Optional[str], scope: Iterable[str], household: bool) -> bool:
    """A notebook is visible if its owner is in the profile's scope.

    Without an owner, or of an agent (BRAIN_AGENT_USER), it belongs to the house: only
    whoever has the installation's main user in their scope sees it — the same
    rule as the SiYuan wiki (a single account, theirs)."""
    if owner and owner not in agent_user_ids():
        return owner in set(scope)
    return household


async def wiki_notebooks(scope: List[str], household: bool) -> List[dict]:
    if not siyuan_source_on():
        return []
    owners = await notebook_owners()
    names = _OWNERS.get("names") or {}
    out = []
    for nid, owner in owners.items():
        if notebook_visible(owner, scope, household):
            out.append({"id": nid, "name": names.get(nid) or nid, "owner": owner})
    out.sort(key=lambda n: (n["name"] or "").lower())
    return out


async def _check_notebook(nid: str, scope: List[str], household: bool) -> None:
    owners = await notebook_owners()
    if nid not in owners or not notebook_visible(owners[nid], scope, household):
        # 404 and not 403: the existence of someone else's notebook is not confirmed
        raise ApiError(404, "not_found", "notebook not found")


async def wiki_docs(notebook: str, path: str, scope: List[str], household: bool) -> dict:
    if not siyuan_source_on():
        return {"notebook": notebook, "path": path or "/", "docs": []}
    await _check_notebook(notebook, scope, household)
    if not re.match(r"^/[0-9a-z/\-]*(\.sy)?$", path or "/"):
        raise ApiError(422, "request.invalid", "invalid path")
    d = await _sy("/api/filetree/listDocsByPath", {"notebook": notebook, "path": path or "/"})
    files = []
    for f in (d or {}).get("files") or []:
        files.append({"id": f.get("id"), "name": f.get("name") or "", "path": f.get("path"),
                      "children": int(f.get("subFileCount") or 0), "updated": f.get("mtime"),
                      "size": f.get("size")})
    return {"notebook": notebook, "path": path or "/", "docs": files}


_MARK = re.compile(r"</?mark>")


def _clean(s: str) -> str:
    return _MARK.sub("", (s or "")).replace("&#39;", "'").replace("&amp;", "&").replace("&quot;", '"')


async def wiki_search(q: str, scope: List[str], household: bool, limit: int) -> List[dict]:
    if not siyuan_source_on():
        return []
    owners = await notebook_owners()
    allowed = {nid for nid, o in owners.items() if notebook_visible(o, scope, household)}
    names = _OWNERS.get("names") or {}
    if not allowed:
        return []
    d = await _sy("/api/search/fullTextSearchBlock",
                  {"query": q, "method": 0, "page": 1, "pageSize": min(limit * 3, 64), "groupBy": 1})
    out: List[dict] = []
    for b in (d or {}).get("blocks") or []:
        if b.get("box") not in allowed:
            continue
        kids = b.get("children") or []
        snippet = next((_clean(k.get("content")) for k in kids if k.get("type") != "NodeDocument"), "")
        out.append({"id": b.get("rootID") or b.get("id"), "title": _clean(b.get("content")),
                    "hpath": _clean(b.get("hPath")), "notebook": b.get("box"),
                    "notebook_name": names.get(b.get("box")), "snippet": snippet[:300]})
        if len(out) >= limit:
            break
    return out


WIKI_TEXT_CAP = 80_000


async def wiki_doc(doc_id: str, scope: List[str], household: bool) -> dict:
    if not siyuan_source_on():
        raise ApiError(404, "not_found", "document not found")
    if not SIYUAN_ID.match(doc_id or ""):
        raise ApiError(422, "request.invalid", "invalid document id")
    info = await _sy("/api/block/getBlockInfo", {"id": doc_id})
    box = (info or {}).get("box")
    if not box:
        raise ApiError(404, "not_found", "document not found")
    await _check_notebook(box, scope, household)
    md = await _sy("/api/export/exportMdContent", {"id": doc_id}, timeout=25)
    text = (md or {}).get("content") or ""
    return {"id": doc_id, "notebook": box, "title": (info or {}).get("rootTitle") or "",
            "hpath": (md or {}).get("hPath") or "", "markdown": text[:WIKI_TEXT_CAP],
            "truncated": len(text) > WIKI_TEXT_CAP,
            "link": f"siyuan://blocks/{doc_id}"}


# ── Weather (Open-Meteo, no key) ────────────────────────────────────────────
_WX: Dict[Tuple[float, float], Tuple[float, dict]] = {}
WX_TTL = 900.0


def home() -> Optional[Dict[str, Any]]:
    """Where home is, for weather without coordinates: `WEATHER_HOME_NAME`,
    `WEATHER_HOME_LAT`, `WEATHER_HOME_LON`. No default: the city belongs to
    whoever installs, not to the source. None if the coordinates are missing."""
    import os
    try:
        lat = float(os.getenv("WEATHER_HOME_LAT", "") or "nan")
        lon = float(os.getenv("WEATHER_HOME_LON", "") or "nan")
    except ValueError:
        return None
    if lat != lat or lon != lon:          # NaN: not set
        return None
    return {"name": (_inst.getenv("WEATHER_HOME_NAME") or "").strip() or None, "lat": lat, "lon": lon}


async def weather(lat: float, lon: float, place: Optional[str], days: int = 4) -> dict:
    from .tools.weather import WMO
    key = (round(lat, 2), round(lon, 2))
    hit = _WX.get(key)
    if hit and hit[0] > time.time():
        return dict(hit[1], place=place or hit[1].get("place"))
    try:
        r = await http.client().get("https://api.open-meteo.com/v1/forecast", timeout=6, params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": days,
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    except httpx.HTTPError as e:
        raise _upstream("Open-Meteo", e)
    if r.status_code >= 400:
        raise ApiError(502, "upstream.error", f"Open-Meteo HTTP {r.status_code}")
    d = r.json()
    cur = d.get("current") or {}
    dy = d.get("daily") or {}
    out = {
        "place": place, "lat": lat, "lon": lon,
        "current": {"temp": cur.get("temperature_2m"), "feels": cur.get("apparent_temperature"),
                    "code": cur.get("weather_code"), "text": WMO.get(cur.get("weather_code"), ""),
                    "wind": cur.get("wind_speed_10m"), "is_day": bool(cur.get("is_day", 1))},
        "daily": [{"date": t, "code": dy["weather_code"][i], "text": WMO.get(dy["weather_code"][i], ""),
                   "min": dy["temperature_2m_min"][i], "max": dy["temperature_2m_max"][i],
                   "rain_pct": (dy.get("precipitation_probability_max") or [None] * 99)[i]}
                  for i, t in enumerate(dy.get("time") or [])],
    }
    if len(_WX) > 200:
        _WX.clear()
    _WX[key] = (time.time() + WX_TTL, out)
    return out
