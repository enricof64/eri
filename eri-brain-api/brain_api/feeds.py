# SPDX-License-Identifier: MPL-2.0
"""Personal data feeds: location (the generic `where_am_i` feed, Dawarich or the phone), and the LEGACY finance (Wealthfolio) and wearables routes, served only while `legacy_feeds` says so."""

import httpx
import os
import time
from urllib.parse import quote
from brain_core.auth.deps import require_actor as any_actor, require_scope as require_scope_dep
from brain_core.scopes import labels as _labels
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from typing import Dict, List, Optional, Tuple
from .config import (
    DAWARICH_HOST,
    DAWARICH_OWNER,
    DAWARICH_TOKEN,
    DAWARICH_URL,
    DEFAULT_USER,
    RAG_API,
    SHARED_SCOPE,
    WEALTHFOLIO_OWNER,
    WEALTHFOLIO_URL,
    _REST_H,
    _WF_PASSWORD_FILE,
)
from . import connector_guard as _cg
from . import legacy_feeds as _legacy
from .identity import _memberships, known_users, require_service_user, service_config

router = APIRouter()

def _dawarich_headers() -> dict:
    # Rails host authorization: Dawarich only answers when it believes it is
    # being reached through its public hostname over https.
    return {"Host": DAWARICH_HOST, "X-Forwarded-Proto": "https"}

def _wealthfolio_target(user: str) -> tuple:
    """(URL, password) of `user`'s Wealthfolio instance, or ("", "").

    URL and password come from the user's connection; env and secrets file
    apply only to WEALTHFOLIO_OWNER — URL included (audit
    2026-10-11, finding 22: a single WEALTHFOLIO_URL for everyone meant that
    a second user's password was tried against the first one's instance)."""
    u = (user or "").strip().lower()
    env_pw = ""
    if u == WEALTHFOLIO_OWNER:
        env_pw = os.getenv("WEALTHFOLIO_PASSWORD", "")
        if not env_pw:
            try:
                with open(_WF_PASSWORD_FILE) as f:
                    env_pw = f.read().strip()
            except OSError:
                env_pw = ""
    return _labels.wealthfolio_target(u, service_config(u, "wealthfolio"),
                                      owner=WEALTHFOLIO_OWNER, env_url=WEALTHFOLIO_URL,
                                      env_password=env_pw)

def _wealthfolio_password_for(user: str) -> str:
    return _wealthfolio_target(user)[1]

def _wealthfolio_url_for(user: str) -> str:
    return _wealthfolio_target(user)[0]

# Session cookie PER USER and per instance: with a global cache the
# cookie of the first one who asked was reused for anyone until expiry.
_wf_auth: Dict[tuple, tuple] = {}

async def _wealthfolio_cookie(c, user: str) -> str:
    """Login cookie (wf_session), cache ~50 min (TTL server 3600s)."""
    url, pw = _wealthfolio_target(user)
    if not (url and pw):
        raise HTTPException(404, f"no Wealthfolio connection for '{user}'")
    key = ((user or "").strip().lower(), url)
    hit = _wf_auth.get(key)
    if hit and hit[0] and time.time() < hit[1]:
        return hit[0]
    r = await c.post(f"{url}/api/v1/auth/login", json={"password": pw})
    r.raise_for_status()
    cookie = (r.headers.get("set-cookie") or "").split(";", 1)[0]
    _wf_auth[key] = (cookie, time.time() + 3000)
    return cookie

def _eur(x: float) -> str:
    """Formato importi italiano: 1.234.567,89"""
    return f"{x:,.2f}".replace(",", "§").replace(".", ",").replace("§", ".")


# ── Dawarich location proxy (GPS heatmap + photo-day markers) ────────────────
# Read-only feed for the dashboard "Mappa" tab. Points come from Dawarich
# (paginated REST); photo days come from the RAG index (immich-YYYY-MM-DD docs)
# so no call to Immich itself is needed.

def _location_ready():
    if not _dawarich_all_tokens():
        raise HTTPException(503, "no dawarich tokens configured (registry or DAWARICH_TOKEN)")

def _dawarich_token(user_id: str) -> str:
    # Dawarich accounts are personal: registry first, legacy env fallback.
    # The bare DAWARICH_TOKEN belongs to DAWARICH_OWNER; everyone else brings
    # their own as DAWARICH_TOKEN_<USER>.
    tok = service_config(user_id, "dawarich").get("token", "")
    if tok:
        return tok
    if user_id == DAWARICH_OWNER:
        return DAWARICH_TOKEN
    return os.getenv(f"DAWARICH_TOKEN_{user_id.upper()}", "")

def _dawarich_all_tokens() -> Dict[str, str]:
    tokens = {u: service_config(u, "dawarich").get("token", "") for u in known_users()}
    if not tokens.get(DAWARICH_OWNER):
        tokens[DAWARICH_OWNER] = DAWARICH_TOKEN
    for k, v in os.environ.items():
        if k.startswith("DAWARICH_TOKEN_") and v:
            tokens.setdefault(k.removeprefix("DAWARICH_TOKEN_").lower(), v)
    return {u: t for u, t in tokens.items() if t}

async def _fetch_dawarich_points(c: httpx.AsyncClient, token: str,
                                 start: str, end: str) -> List[Tuple[float, float, int]]:
    pts: List[Tuple[float, float, int]] = []
    page, total_pages = 1, 1
    while page <= total_pages and page <= 200:   # hard cap: 200k points
        r = await c.get(f"{DAWARICH_URL}/api/v1/points",
            params={"api_key": token,
                    "start_at": _iso_day(start), "end_at": _iso_day(end, True),
                    "per_page": 1000, "page": page})
        r.raise_for_status()
        try:
            total_pages = int(r.headers.get("x-total-pages", page))
        except (TypeError, ValueError):
            total_pages = page
        batch = r.json()
        if not batch:
            break
        for p in batch:
            try:
                pts.append((float(p["latitude"]), float(p["longitude"]),
                            int(p["timestamp"])))
            except (KeyError, TypeError, ValueError):
                continue
        page += 1
    return pts

def _meet_points(tracks: Dict[str, List[Tuple[float, float, int]]],
                 window_s: int, radius_m: float) -> List[List[float]]:
    """Points where two different users were within radius_m of each other
    inside a window_s time window ("we were together here")."""
    import math
    def close(p, q):
        dy = (p[0] - q[0]) * 111320.0
        dx = (p[1] - q[1]) * 111320.0 * math.cos(math.radians((p[0] + q[0]) / 2))
        return dx * dx + dy * dy <= radius_m * radius_m
    users = list(tracks)
    for u in users:
        tracks[u] = sorted(tracks[u], key=lambda p: p[2])
    matched: Dict[str, set] = {u: set() for u in users}
    for ai in range(len(users)):
        for bi in range(ai + 1, len(users)):
            a, b = tracks[users[ai]], tracks[users[bi]]
            j0 = 0
            for i, pa in enumerate(a):
                while j0 < len(b) and b[j0][2] < pa[2] - window_s:
                    j0 += 1
                j = j0
                while j < len(b) and b[j][2] <= pa[2] + window_s:
                    if close(pa, b[j]):
                        matched[users[ai]].add(i)
                        matched[users[bi]].add(j)
                    j += 1
    out: List[List[float]] = []
    for u in users:
        out.extend([tracks[u][i][0], tracks[u][i][1]] for i in sorted(matched[u]))
    return out

def _iso_day(value: str, end_of_day: bool = False) -> str:
    """Accept YYYY-MM-DD or full ISO; return an ISO timestamp for Dawarich."""
    v = value.strip()
    if len(v) == 10:  # bare date
        return f"{v}T23:59:59Z" if end_of_day else f"{v}T00:00:00Z"
    return v

@router.get("/v1/location/points")
async def location_points(start: Optional[str] = None, end: Optional[str] = None,
                          max_points: int = 20000, user_id: str = "",
                          meet_window: int = 900, meet_radius: float = 250.0,
                          act = Depends(any_actor)):
    # GPS history is a personal service: a `reader` grant does not open it.
    user_id = require_service_user(user_id)
    _location_ready()
    from datetime import date as _date, timedelta as _timedelta
    today = _date.today()
    if start:
        try:
            _date.fromisoformat(start[:10])
        except ValueError:
            raise HTTPException(400, f"Invalid date: {start!r}")
    if end:
        try:
            _date.fromisoformat(end[:10])
        except ValueError:
            raise HTTPException(400, f"Invalid date: {end!r}")
    start = start or (today - _timedelta(days=30)).isoformat()
    end   = end or today.isoformat()

    # the shared scope = only the places where two profiles were together
    # (spatio-temporal intersection of their tracks)
    if user_id == SHARED_SCOPE:
        # Only the members of the shared group: the tokens of every other registered person
        # are none of this group's business (and their names would be listed below).
        members = {u for u in known_users() if SHARED_SCOPE in _memberships(u)}
        tokens = {u: t for u, t in _dawarich_all_tokens().items() if u in members}
        if len(tokens) < 2:
            return {"points": [], "count": 0, "start": start, "end": end,
                    "no_source": True, "user_id": user_id,
                    "detail": "the shared scope shows places visited together: it needs "
                              "Dawarich tokens for at least 2 profiles "
                              "(add DAWARICH_TOKEN_<USER> for the second one)"}
        tracks: Dict[str, List[Tuple[float, float, int]]] = {}
        active_token = ""
        try:
            async with httpx.AsyncClient(timeout=60, headers=_dawarich_headers()) as c:
                for u, t in tokens.items():
                    active_token = t
                    tracks[u] = await _fetch_dawarich_points(c, t, start, end)
        except httpx.HTTPError as e:
            detail = f"Dawarich unreachable: {type(e).__name__}: {e}"
            if active_token:
                detail = detail.replace(active_token, "***")
            raise HTTPException(502, detail)
        pts = _meet_points(tracks, meet_window, meet_radius)
        if max_points > 0 and len(pts) > max_points:
            k = -(-len(pts) // max_points)
            pts = pts[::k]
        return {"points": pts, "count": len(pts), "start": start, "end": end,
                "users": sorted(tokens), "meet_window": meet_window,
                "meet_radius": meet_radius}

    token = _dawarich_token(user_id)
    if not token:
        return {"points": [], "count": 0, "start": start, "end": end,
                "no_source": True, "user_id": user_id}
    try:
        async with httpx.AsyncClient(timeout=30, headers=_dawarich_headers()) as c:
            raw = await _fetch_dawarich_points(c, token, start, end)
    except httpx.HTTPError as e:
        detail = f"Dawarich unreachable: {type(e).__name__}: {e}"
        if token:
            detail = detail.replace(token, "***")
        raise HTTPException(502, detail)
    pts = [[p[0], p[1]] for p in raw]
    if max_points > 0 and len(pts) > max_points:
        k = -(-len(pts) // max_points)          # ceil → uniform every k-th point
        pts = pts[::k]
    return {"points": pts, "count": len(pts), "start": start, "end": end}

@router.get("/v1/location/photodays")
async def location_photodays(user_id: str = "", act = Depends(require_scope_dep())):
    try:
        async with httpx.AsyncClient(timeout=15, headers=_REST_H) as c:
            r = await c.get(f"{RAG_API}/v1/sources",
                            params={"user_id": user_id, "source": "immich"})
            r.raise_for_status()
            sources = r.json().get("sources", [])
    except httpx.HTTPError as e:
        raise HTTPException(502, f"RAG API unreachable: {type(e).__name__}: {e}")
    days = [{"date": s["doc_id"].removeprefix("immich-"), "title": s.get("title", "")}
            for s in sources if s.get("doc_id", "").startswith("immich-")]
    days.sort(key=lambda d: d["date"], reverse=True)
    return {"days": days}

@router.get("/v1/finance/overview")
async def finance_overview(user_id: str = "", act = Depends(any_actor)):
    """Net worth and accounts, read from Wealthfolio at call time.

    Live passthrough like /v1/location/*, not a RAG read: the indexed
    snapshots are weekly, and a card showing last Sunday's net worth
    while saying «oggi» is wrong in a silent way. The RAG serves to
    answer «how much did I have in July», this route to answer «how much do I have».

    Valuations carry their date (`as_of`): it is not the date of the call.
    Wealthfolio values at end of day, so an account can be stuck at
    yesterday, and whoever shows the data must be able to say so instead of making people believe it is
    of the instant.
    """
    _legacy.require("finance")
    user = require_service_user(user_id)      # a reader grant does not open somebody's net worth
    if not _wealthfolio_password_for(user):
        raise HTTPException(404, f"no Wealthfolio connection for '{user}'")
    try:
        async with _cg.client(user, timeout=30) as c:
            hdr = {"Cookie": await _wealthfolio_cookie(c, user)}
            wf_url = _wealthfolio_url_for(user)
            ra = await c.get(f"{wf_url}/api/v1/accounts", headers=hdr)
            rv = await c.get(f"{wf_url}/api/v1/valuations/latest", headers=hdr)
            ra.raise_for_status(); rv.raise_for_status()
    except httpx.HTTPError as e:
        raise HTTPException(502, f"Wealthfolio unreachable: {type(e).__name__}")
    conti = {a["id"]: a for a in ra.json()}
    vals = rv.json() or []
    voci = []
    for v in vals:
        a = conti.get(v.get("accountId")) or {}
        voci.append({
            "id": v.get("accountId"),
            "nome": (a.get("name") or v.get("accountId") or "").strip(),
            "gruppo": (a.get("group") or a.get("accountType") or "").strip(),
            "valuta": a.get("currency") or "EUR",
            "valore": float(v.get("totalValueBase") or 0),
            "as_of": v.get("valuationDate") or "",
        })
    voci.sort(key=lambda x: -abs(x["valore"]))
    totale = sum(v["valore"] for v in voci)
    per_gruppo: Dict[str, float] = {}
    for v in voci:
        per_gruppo[v["gruppo"] or "—"] = per_gruppo.get(v["gruppo"] or "—", 0.0) + v["valore"]
    # `as_of` alone lies by omission, and not by a little: it is the MAXIMUM of the
    # account dates, but the account that weighs almost all of the total may be
    # stuck days earlier (Wealthfolio values each account on its own). Whoever
    # reads only `as_of` shows a net worth "of today" made of old
    # valuations.
    #
    # The range lives here and not only in the interface: leaving each consumer to
    # derive it means the next one will forget it, and will get it wrong
    # silently exactly as would have happened here.
    date = [v["as_of"] for v in voci if v["as_of"]]
    return {
        "user_id": user, "totale": totale,
        "as_of": max(date, default=""),
        "as_of_piu_vecchia": min(date, default=""),
        "conti": voci,
        "per_gruppo": sorted(({"gruppo": g, "valore": t} for g, t in per_gruppo.items()),
                             key=lambda x: -abs(x["valore"])),
    }

WEARABLES_URL   = os.getenv("WEARABLES_URL", "")
WEARABLES_TOKEN = os.getenv("WEARABLES_TOKEN", "")
WEARABLES_OWNER = (os.getenv("WEARABLES_OWNER") or DEFAULT_USER).strip().lower()

def _wearables_conf(user: str) -> tuple:
    """(url, token, user_id) for the profile, from the registry with fallback to env."""
    cfg = service_config(user, "wearables") or {}
    url = (cfg.get("url") or WEARABLES_URL or "").rstrip("/")
    token = cfg.get("token") or (WEARABLES_TOKEN if user == WEARABLES_OWNER else "")
    # The env id is the owner's account: a second person who saved url+token without an id
    # must not be handed it.
    uid = cfg.get("user_id") or (os.getenv("WEARABLES_USER_ID", "") if user == WEARABLES_OWNER else "")
    return url, token, uid

@router.get("/v1/health/wearables")
async def health_wearables(user_id: str = "", limit: int = 30,
                           act = Depends(any_actor)):
    """Recovery and sleep scores, read from Open-Wearables on the spot.

    Same choice as finance and location: passthrough, not RAG. The indexed daily
    document serves «how did I sleep in July»;
    this route serves «how am I today», and for that an archive updated
    every six hours is not enough.

    Scores arrive already split by category (`recovery`, `sleep`) with
    their components — HRV, resting heart rate, SpO2, skin temperature. They are
    passed through as they are instead of being reduced to one number: the score alone
    says «55», the components say why.
    """
    _legacy.require("health")
    user = require_service_user(user_id)      # sleep and HRV are not part of a reader grant
    url, token, uid = _wearables_conf(user)
    if not (url and token and uid):
        raise HTTPException(404, f"no Open-Wearables connection for '{user}'")
    # An address typed by a person is vetted (SSRF) unless they are an administrator (the
    # operator's own instance); the server's own env URL is always trusted.
    from_env = not (service_config(user, "wearables") or {}).get("url")
    try:
        async with _cg.client(user, trusted=True if from_env else None, timeout=30) as c:
            r = await c.get(f"{url}/api/v1/users/{quote(str(uid), safe='')}/health-scores",
                            params={"limit": max(1, min(limit, 200))},
                            headers={"X-Open-Wearables-API-Key": token,
                                     "Accept": "application/json"})
            r.raise_for_status()
            corpo = r.json() or {}
    except httpx.HTTPError as e:
        # The token travels in a header, not in the URL, so it cannot
        # appear in httpx's message — but it is scrubbed anyway, because
        # tomorrow that call might change shape.
        raise HTTPException(502, f"Open-Wearables unreachable: {type(e).__name__}")
    punteggi = corpo.get("data") if isinstance(corpo, dict) else corpo
    serie: Dict[str, list] = {}
    for p in (punteggi or []):
        cat = p.get("category") or "altro"
        serie.setdefault(cat, []).append({
            "valore": p.get("value"),
            "quando": p.get("recorded_at") or "",
            "provider": p.get("provider") or "",
            "componenti": {k: (v or {}).get("value")
                           for k, v in (p.get("components") or {}).items()},
        })
    for v in serie.values():
        v.sort(key=lambda x: x["quando"], reverse=True)
    return {"user_id": user, "categorie": sorted(serie),
            "ultimi": {c: (v[0] if v else None) for c, v in serie.items()},
            "serie": serie}

def _place_name(pt: dict) -> str:
    """The readable name of the place, from the reverse geocoding Dawarich already does.

    We go up by specificity: the place name if there is one ('Le Ruble'), then the
    municipality, then the department, then the region. If there is nothing we return an empty
    string and the caller will show the coordinates: better two honest numbers
    than an invented name.
    """
    props = ((pt.get("geodata") or {}).get("properties") or {})
    pezzi = []
    for chiave in ("name", "city", "county", "state", "country"):
        v = (props.get(chiave) or "").strip() if isinstance(props.get(chiave), str) else ""
        if not v and chiave in ("city", "country"):
            v = (pt.get(chiave) or "").strip() if isinstance(pt.get(chiave), str) else ""
        if v and v not in pezzi:
            pezzi.append(v)
    return ", ".join(pezzi[:3])

@router.get("/v1/location/current")
async def location_current(user_id: str = "", act = Depends(any_actor)):
    """The last known position, with how old it is.

    WHY the age is in the response and not a detail: the phone does not track
    continuously. With the distance filter at 100 m and tracking that starts only
    when the app is opened, the last point can be hours old. An endpoint that
    returned a position without saying how old it is would make the assistant
    say "sei a X" when X is where you were this morning — that is, a
    wrong answer stated with confidence, which is the worst way to be wrong.
    Whoever consumes this route must be able to choose whether to trust it, and to do so must
    know.
    """
    _location_ready()
    user = require_service_user(user_id)
    token = _dawarich_token(user)
    if not token:
        raise HTTPException(404, f"no Dawarich token for '{user}'")
    try:
        async with httpx.AsyncClient(timeout=30, headers=_dawarich_headers()) as c:
            r = await c.get(f"{DAWARICH_URL}/api/v1/points",
                            params={"api_key": token, "per_page": 1, "order": "desc"})
            r.raise_for_status()
            punti = r.json() or []
    except httpx.HTTPError as e:
        # The token ends up in the URL (Dawarich's API wants it in the query), so it
        # may appear in httpx's error message: it must be removed before
        # returning it, otherwise a credential leaks out in a 502.
        raise HTTPException(502, f"Dawarich unreachable: {type(e).__name__}: {e}".replace(token, "***"))
    if not punti:
        return {"user_id": user, "found": False,
                "detail": "nessun punto GPS registrato per questo profilo"}
    pt = punti[0]
    try:
        lat = float(pt.get("latitude")); lon = float(pt.get("longitude"))
    except (TypeError, ValueError):
        raise HTTPException(502, "Dawarich point without usable coordinates")
    ts = int(pt.get("timestamp") or 0)
    eta = max(0, int(time.time()) - ts) if ts else None
    return {
        "user_id": user, "found": True,
        "lat": lat, "lon": lon,
        "place": _place_name(pt),
        "timestamp": ts,
        "at": datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else None,
        "age_seconds": eta,
        "age_human": _eta_leggibile(eta),
        "accuracy_m": pt.get("accuracy"),
    }

def _eta_leggibile(secondi: Optional[int]) -> str:
    """Rounds to the nearest, does not truncate.

    Truncating always underestimates the age: 1h53m would become "1 ora fa", i.e. the
    data would seem fresher than it is. It is the error in the wrong
    direction — this whole endpoint exists so that the assistant does not say
    "sei a X" when X is old.
    """
    if secondi is None:
        return "eta' sconosciuta"
    if secondi < 120:
        return "adesso"
    if secondi < 3600:
        return f"{round(secondi / 60)} minuti fa"
    if secondi < 86400:
        ore = round(secondi / 3600)
        return f"{ore} or{'a' if ore == 1 else 'e'} fa"
    giorni = round(secondi / 86400)
    return f"{giorni} giorn{'o' if giorni == 1 else 'i'} fa"
