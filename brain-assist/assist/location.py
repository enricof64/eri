# SPDX-License-Identifier: MPL-2.0
"""Location of the household members: consent, Dawarich credentials, reading.

Asked for by the owner on 2026-10-07: «dove sono?», «dov'è Bob adesso?» (where am I? where is Bob now?).

Three rules, in this order:

1. **Consent.** Asking for ANOTHER person's location requires that they
   share with the family (`share_with: ["family"]`). The setting lives on the
   server (`LOCATION_SHARING_STORE`, default `/data/location_sharing.json`) and
   only the person themselves can change it (or the administrator, in which case the person
   receives a notification). Two distinct consents (audit 2026-10-11, finding 12):
   `share_with` opens the CURRENT location; history («dov'era ieri», «alle
   10», the map points) additionally requires `share_history: true`.
   Default: OFF for everyone (opt-in). `LOCATION_SHARE_DEFAULT_USERS` can
   turn on the current location only by default for some users; history
   always remains an explicit choice.
   Group: the asker must be a MEMBER of a group the person
   shares with (registry, `memberships`); whoever is unknown (unknown
   sender in a group) sees nobody.
   Consent is checked BEFORE credentials: someone without consent is not even
   told whether the other person has Dawarich.
2. **The person's credentials.** Everyone has their own Dawarich account: the
   per-user `dawarich` connector of the eri-brain-api registry
   (`GET /v1/internal/connections/dawarich`, service token). No fallback
   to someone else's account.
3. **Honesty about age.** The «real time» is the last point the phone
   sent: how old it is is always stated, and beyond `STALE_S` the model
   is warned not to say «è lì adesso» (they are there now).

Every reading of another person's location is logged
(`LOCATION_LOOKUP_LOG`, JSONL, NEVER coordinates) and, if the person wants it
(default yes), they get a notification «ERI ha mostrato la tua posizione a …» (ERI showed your location to …).
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import brain, dates, http
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.location")

SHARE_TARGETS = ("family",)
STALE_S = 30 * 60            # beyond: "non dire che e' li' adesso" (do not say they are there now)
MOVING_MPS = 0.8             # ~3 km/h: sotto e' rumore del GPS
NOTIFY_THROTTLE_S = 15 * 60  # one notification per asker/person-sought pair
CRED_TTL_S = 60.0


# ── consent (JSON file in /data, like the notification preferences) ────────

def _store_path() -> str:
    return os.getenv("LOCATION_SHARING_STORE", "/data/location_sharing.json")


def _log_path() -> str:
    return os.getenv("LOCATION_LOOKUP_LOG", "/data/location_lookups.jsonl")


_LOCK = asyncio.Lock()


def _load() -> Dict[str, Any]:
    try:
        with open(_store_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        # Fail-closed: an unreadable file must not turn on anyone's
        # sharing. Defaults remain those of the code.
        log.exception("consenso posizione illeggibile: %s", _store_path())
        return {}


def _save(d: Dict[str, Any]) -> None:
    path = _store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


async def _default_on_users() -> List[str]:
    """Users whose CURRENT position is shared until they choose: only the
    ones listed in LOCATION_SHARE_DEFAULT_USERS. Unset/empty = nobody (it was
    the install's primary user until 2026-10-11: sharing by default is not
    consent)."""
    raw = os.getenv("LOCATION_SHARE_DEFAULT_USERS") or ""
    return [u.strip().lower() for u in raw.split(",") if u.strip()]


async def sharing(user_id: str) -> Dict[str, Any]:
    """Impostazione EFFETTIVA (scelta esplicita o default)."""
    raw = ((_load().get("users") or {}).get(user_id) or {})
    if isinstance(raw.get("share_with"), list):
        share = [s for s in raw["share_with"] if s in SHARE_TARGETS]
        explicit = True
    else:
        share = ["family"] if user_id in await _default_on_users() else []
        explicit = False
    nol = raw.get("notify_on_lookup")
    # history only together with an audience, and only when chosen explicitly
    hist = bool(share) and raw.get("share_history") is True
    return {"user_id": user_id, "share_with": share, "share_history": hist,
            "notify_on_lookup": True if nol is None else bool(nol),
            "explicit": explicit, "updated": raw.get("updated"),
            "updated_by": raw.get("updated_by")}


async def set_sharing(user_id: str, by: str, share_with: Optional[List[str]] = None,
                      notify_on_lookup: Optional[bool] = None,
                      share_history: Optional[bool] = None) -> Dict[str, Any]:
    if share_with is not None:
        bad = [s for s in share_with if s not in SHARE_TARGETS]
        if bad:
            raise ApiError(422, "location.share_with",
                           f"unknown target(s) {bad} (allowed: {list(SHARE_TARGETS)} or [])")
    async with _LOCK:
        d = _load()
        cur = d.setdefault("users", {}).setdefault(user_id, {})
        if share_with is not None:
            cur["share_with"] = sorted(set(share_with))
        if notify_on_lookup is not None:
            cur["notify_on_lookup"] = bool(notify_on_lookup)
        if share_history is not None:
            cur["share_history"] = bool(share_history)
        cur["updated"] = time.time()
        cur["updated_by"] = by
        d["version"] = 1
        _save(d)
    log.info("LOCATION_SHARING user=%s by=%s share_with=%s history=%s notify=%s", user_id, by,
             share_with, share_history, notify_on_lookup)
    return await sharing(user_id)


async def access_denied(requester: str, target: str, history: bool) -> Optional[str]:
    """Why `requester` may NOT see `target`'s position, or None if allowed.
    For another person only (one's own position needs no consent).

    - `denied_consent`: the target shares with nobody;
    - `denied_history`: the target shares the current position, not history;
    - `denied_audience`: the requester is unknown or not a member of any
      group the target shares with."""
    s = await sharing(target)
    if not s["share_with"]:
        return "denied_consent"
    if history and not s["share_history"]:
        return "denied_history"
    reg = await brain.registry()
    me = (reg.get("users", {}).get(requester) or {}) if requester else {}
    groups = {str(g or "").strip().lower() for g in me.get("memberships") or []}
    if not requester or not groups.intersection(s["share_with"]):
        return "denied_audience"
    return None


async def guard_app_lookup(p: Principal, uid: str, history: bool, what: str) -> None:
    """App routes that read a position for `uid` (already through
    `p.ensure`): another person needs consent + audience exactly like the
    `location` tool; a shared group or an agent has no position (the
    `user_id=family` points route used to bypass consent). Every lookup of
    another person is logged and notified."""
    if uid == p.user_id and await _human(uid):
        return
    if not await _human(uid):
        raise ApiError(403, "location.not_personal", "location exists only for personal profiles")
    requester = p.user_id if await _human(p.user_id) else ""
    why = await access_denied(requester, uid, history)
    if why:
        log_lookup(requester, uid, why, role="app", channel=what)
        raise ApiError(403, f"location.{why}", "this person does not share their location with you")
    log_lookup(requester, uid, "shown", role="app", channel=what, requester_name=p.display_name)
    try:
        await notify_located(uid, p.display_name or requester, requester)
    except Exception:  # noqa: BLE001 — a failed notice must not fail the read
        log.exception("notifica di posizione a %s fallita", uid)


# ── read log (who asked for whose location) ────────────────────────────────

def log_lookup(requester: str, target: str, outcome: str, *, role: str = "",
               channel: str = "", requester_name: str = "") -> None:
    """One line per reading of ANOTHER person's location. Never coordinates."""
    rec = {"ts": time.time(), "requester": requester or "?", "requester_name": requester_name,
           "target": target, "outcome": outcome, "role": role, "channel": channel}
    log.info("LOCATION_LOOKUP requester=%s target=%s outcome=%s role=%s channel=%s",
             rec["requester"], target, outcome, role, channel)
    try:
        path = _log_path()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("registro letture posizione non scrivibile: %s", _log_path())


def recent_lookups(target: str, limit: int = 20) -> List[Dict[str, Any]]:
    try:
        with open(_log_path(), encoding="utf-8") as f:
            lines = f.readlines()[-2000:]
    except FileNotFoundError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("target") == target:
            out.append({k: r.get(k) for k in ("ts", "requester", "requester_name", "outcome",
                                               "role", "channel")})
            if len(out) >= limit:
                break
    return out


_LAST_NOTIFY: Dict[Tuple[str, str], float] = {}


async def notify_located(target: str, requester_label: str, requester_key: str) -> bool:
    """Notifies the person sought (if they want it). At most one notification every
    `NOTIFY_THROTTLE_S` for the same pair: all readings are logged,
    notifications are not (three questions in a row are not three different events)."""
    if not (await sharing(target))["notify_on_lookup"]:
        return False
    key = (requester_key, target)
    now = time.time()
    if now - _LAST_NOTIFY.get(key, 0) < NOTIFY_THROTTLE_S:
        return False
    _LAST_NOTIFY[key] = now
    from .notify import notify
    from .speaker import speaker_name
    res = await notify(target, {"title": "Posizione condivisa",
                                "body": f"{speaker_name(target)} ha mostrato la tua posizione a {requester_label}."},
                       category="message", source="location")
    return res.delivered


def reset_state() -> None:
    _LAST_NOTIFY.clear()
    _CRED.update({"exp": 0.0, "users": {}})
    _GEO.clear()


# ── the person's Dawarich credentials (eri-brain-api registry) ──────────────────
_CRED: Dict[str, Any] = {"exp": 0.0, "users": {}}


async def dawarich_conf(user_id: str) -> Optional[Dict[str, str]]:
    """{url, token, host} of THIS person's `dawarich` connector, or None."""
    if _CRED["exp"] < time.time():
        d = await brain._req("GET", brain._m("/v1/internal/connections/dawarich"), timeout=8)
        _CRED["users"] = {u: c for u, c in (d.get("users") or {}).items() if isinstance(c, dict)}
        _CRED["exp"] = time.time() + CRED_TTL_S
    c = _CRED["users"].get(user_id) or {}
    if not c.get("token") or not c.get("url"):
        return None
    return {"url": str(c["url"]).rstrip("/"), "token": str(c["token"]),
            "host": str(c.get("host") or "")}


async def _dawarich_get(conf: Dict[str, str], params: Dict[str, Any]) -> List[dict]:
    headers = {"X-Forwarded-Proto": "https"}
    if conf.get("host"):
        # Rails host authorization: Dawarich answers only if it believes it is
        # reached by its public name over https (see eri-brain-api).
        headers["Host"] = conf["host"]
    try:
        r = await http.client().get(f"{conf['url']}/api/v1/points", headers=headers, timeout=15,
                                    params={"api_key": conf["token"], **params})
    except httpx.TimeoutException:
        raise ApiError(504, "dawarich.timeout", "Dawarich is not responding")
    except httpx.HTTPError as e:
        # The token goes in the query: never in the error message.
        raise ApiError(502, "dawarich.unreachable",
                       f"Dawarich irraggiungibile ({type(e).__name__})".replace(conf["token"], "***"))
    if r.status_code in (401, 403):
        raise ApiError(502, "dawarich.auth", "the Dawarich API key was rejected")
    if r.status_code >= 400:
        raise ApiError(502, "dawarich.error", f"Dawarich HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError:
        raise ApiError(502, "dawarich.error", "Dawarich answered with non-JSON")
    return data if isinstance(data, list) else []


async def latest_points(conf: Dict[str, str], n: int = 2) -> List[dict]:
    """The last `n` points, most recent first."""
    pts = await _dawarich_get(conf, {"per_page": n, "order": "desc"})
    return sorted((p for p in pts if _ts(p)), key=_ts, reverse=True)


async def points_between(conf: Dict[str, str], start: datetime, end: datetime,
                         max_pages: int = 5) -> List[dict]:
    """Points between `start` and `end` (aware), in time order. Cap: 5 pages
    of 1000, i.e. a whole day even with dense tracking."""
    out: List[dict] = []
    for page in range(1, max_pages + 1):
        batch = await _dawarich_get(conf, {
            "start_at": start.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_at": end.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "per_page": 1000, "page": page, "order": "asc"})
        out.extend(batch)
        if len(batch) < 1000:
            break
    s, e = start.timestamp(), end.timestamp()
    return sorted((p for p in out if s <= _ts(p) <= e), key=_ts)


# ── place names ─────────────────────────────────────────────────────────────

def _ts(p: dict) -> int:
    try:
        return int(p.get("timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def _coords(p: dict) -> Optional[Tuple[float, float]]:
    try:
        return float(p["latitude"]), float(p["longitude"])
    except (KeyError, TypeError, ValueError):
        return None


def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def place_from_props(props: Dict[str, Any], fallback: Optional[dict] = None) -> str:
    """'Place name, street number, city' from Photon geocoding (what
    Dawarich stores in `geodata`, or a call of ours)."""
    fb = fallback or {}
    name = _s(props.get("name"))
    street = _s(props.get("street"))
    if street and _s(props.get("housenumber")):
        street = f"{street} {_s(props['housenumber'])}"
    city = _s(props.get("city")) or _s(props.get("town")) or _s(props.get("village")) \
        or _s(fb.get("city")) or _s(props.get("county"))
    country = _s(props.get("country")) or _s(fb.get("country_name")) or _s(fb.get("country"))
    parts: List[str] = []
    for v in (name, street, city, country):
        if v and v not in parts:
            parts.append(v)
    return ", ".join(parts[:3])


def place_of(p: dict) -> str:
    props = ((p.get("geodata") or {}).get("properties") or {}) if isinstance(p.get("geodata"), dict) else {}
    return place_from_props(props, p)


def area_of(p: dict) -> str:
    """Coarser label, for a day's summary: the place (or the
    street) and the city, without the street number (when walking the number changes at every point)."""
    props = ((p.get("geodata") or {}).get("properties") or {}) if isinstance(p.get("geodata"), dict) else {}
    head = _s(props.get("name")) or _s(props.get("street"))
    city = _s(props.get("city")) or _s(p.get("city"))
    parts = [x for x in (head, city) if x]
    return ", ".join(dict.fromkeys(parts))


_GEO: Dict[Tuple[float, float], Tuple[float, str]] = {}


async def reverse_geocode(lat: float, lon: float) -> str:
    """Photon, only when Dawarich has not yet geocoded the point (it does so
    deferred, at 1 point/s on komoot). Empty `PHOTON_URL` = off."""
    base = os.getenv("PHOTON_URL", "https://photon.komoot.io").strip().rstrip("/")
    if not base:
        return ""
    key = (round(lat, 4), round(lon, 4))
    hit = _GEO.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        # The public Photon sees this point: 4 decimals (~11 m) is all a place NAME needs (it was the full float).
        r = await http.client().get(f"{base}/reverse", params={"lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "limit": 1},
                                    timeout=4)
        feats = ((r.json() or {}).get("features") or []) if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return ""
    name = place_from_props((feats[0] or {}).get("properties") or {}) if feats else ""
    if len(_GEO) > 500:
        _GEO.clear()
    _GEO[key] = (time.time() + 86400, name)
    return name


# ── formattazione ───────────────────────────────────────────────────────────

def ago(seconds: Optional[float]) -> str:
    """How old the point is, rounded to the nearest (truncating
    would make it look fresher: the error in the wrong direction)."""
    if seconds is None:
        return "at an unknown time"
    s = max(0, int(seconds))
    if s < 90:
        return "just now"
    if s < 3600:
        m = round(s / 60)
        if m >= 60:
            return "1 hour ago"
        return "1 minute ago" if m == 1 else f"{m} minutes ago"
    if s < 6 * 3600:
        h, m = divmod(round(s / 60), 60)
        hs = "1 hour" if h == 1 else f"{h} hours"
        if m < 5:
            return f"{hs} ago"
        if m > 55:
            h += 1
            return "1 hour ago" if h == 1 else f"{h} hours ago"
        return f"{hs} and {m} minutes ago"
    if s < 86400:
        h = round(s / 3600)
        return f"{h} hours ago"
    d = round(s / 86400)
    return "1 day ago" if d == 1 else f"{d} days ago"


def _hhmm(ts: int, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def _when(ts: int, tz: ZoneInfo, now: float) -> str:
    d = datetime.fromtimestamp(ts, tz).date()
    today = datetime.fromtimestamp(now, tz).date()
    if d == today:
        return f"alle {_hhmm(ts, tz)}"
    if d == today - timedelta(days=1):
        return f"ieri alle {_hhmm(ts, tz)}"
    # weekday computed in code: «04/10» made the model invent the day
    return f"{dates.giorno(d, datetime.fromtimestamp(now, tz))} alle {_hhmm(ts, tz)}"


def _dist_m(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    x = (lo2 - lo1) * math.cos((la1 + la2) / 2)
    return 6371000.0 * math.hypot(x, la2 - la1)


def speed_mps(p: dict, prev: Optional[dict] = None) -> Optional[float]:
    """Speed of the point. Dawarich's `velocity` field is in m/s (from the
    phone, Location.getSpeed); if missing or negative it is derived from the two
    latest points, but only if they are close in time."""
    try:
        v = float(p.get("velocity"))
        if v >= 0 and math.isfinite(v):
            return v
    except (TypeError, ValueError):
        pass
    if prev is not None:
        a, b, dt = _coords(p), _coords(prev), _ts(p) - _ts(prev)
        if a and b and 0 < dt <= 600:
            return _dist_m(a, b) / dt
    return None


def battery_text(p: dict) -> str:
    b = p.get("battery")
    st = (p.get("battery_status") or "").lower()
    if not isinstance(b, (int, float)) or b < 0:
        return ""
    extra = {"charging": " (charging)", "full": " (full)"}.get(st, "")
    return f"battery {int(b)}%{extra}"


def describe_latest(pts: List[dict], name: str, place: str, now: float, tz: ZoneInfo) -> str:
    p = pts[0]
    ts = _ts(p)
    age = now - ts
    head = f"{name}: last position {ago(age)} ({_when(ts, tz, now)})"
    where = place or _coords_text(p)
    bits = [f"{head} — {where}."]
    det = []
    acc = p.get("accuracy")
    if isinstance(acc, (int, float)) and acc > 0:
        det.append(f"accuracy ~{int(round(acc))} m")
    bt = battery_text(p)
    if bt:
        det.append(bt)
    v = speed_mps(p, pts[1] if len(pts) > 1 else None)
    if v is not None and age <= 15 * 60:
        det.append(f"moving, ~{round(v * 3.6)} km/h" if v >= MOVING_MPS else "not moving")
    if det:
        bits.append(" · ".join(det).capitalize() + ".")
    if age > STALE_S:
        bits.append(f"WARNING: the point is {ago(age).removesuffix(' ago')} old; the phone has not "
                    "sent newer positions. Do not say they are there now: say where they were and when.")
    return " ".join(bits)


def _coords_text(p: dict) -> str:
    c = _coords(p)
    # ~100 m: enough to understand the area, without pretending GPS precision.
    return f"unnamed place (coordinates {c[0]:.3f}, {c[1]:.3f})" if c else "unknown place"


def pick_at(pts: List[dict], target: datetime) -> Optional[dict]:
    """The last point not after `target`; if there is none, the first after it."""
    t = target.timestamp()
    before = [p for p in pts if _ts(p) <= t]
    return before[-1] if before else (pts[0] if pts else None)


def describe_at(p: Optional[dict], place: str, name: str, target: datetime, now: float,
                tz: ZoneInfo) -> str:
    label = target.strftime("%H:%M") + ("" if target.date() == datetime.fromtimestamp(now, tz).date()
                                        else f" di {dates.giorno(target, datetime.fromtimestamp(now, tz))}")
    if p is None:
        return f"{name}: no GPS point around {label}."
    dt = abs(_ts(p) - target.timestamp())
    gap = "" if dt < 10 * 60 else f" (closest point: {_hhmm(_ts(p), tz)})"
    return f"{name}, {label}: {place or _coords_text(p)}{gap}."


def describe_day(pts: List[dict], name: str, day_label: str, tz: ZoneInfo, max_items: int = 10) -> str:
    if not pts:
        return f"{name}, {day_label}: no GPS points recorded."
    segs: List[List[Any]] = []   # [label, t_start, t_end]
    for p in pts:
        lab = area_of(p)
        if not lab:
            if segs:
                segs[-1][2] = _ts(p)
            continue
        if segs and segs[-1][0] == lab:
            segs[-1][2] = _ts(p)
        else:
            segs.append([lab, _ts(p), _ts(p)])
    if not segs:
        return (f"{name}, {day_label}: {len(pts)} GPS points, none named yet "
                "(Dawarich geocodes them later).")
    # Short stops (< 10 min) in between are passages: they are removed and
    # equal neighbors are merged, so a walk does not produce 40 lines.
    if len(segs) > max_items:
        keep = [s for i, s in enumerate(segs)
                if i in (0, len(segs) - 1) or s[2] - s[1] >= 600]
        merged: List[List[Any]] = []
        for s in keep:
            if merged and merged[-1][0] == s[0]:
                merged[-1][2] = s[2]
            else:
                merged.append(list(s))
        segs = merged
    more = ""
    if len(segs) > max_items:
        more = f" (+{len(segs) - max_items} short stops)"
        segs = segs[:max_items - 1] + [segs[-1]]
    lines = []
    for lab, a, b in segs:
        span = _hhmm(a, tz) if b - a < 300 else f"{_hhmm(a, tz)}–{_hhmm(b, tz)}"
        lines.append(f"{span} {lab}")
    return f"{name}, {day_label}: " + " · ".join(lines) + more


# ── API dell'app: GET/PUT /v1/app/location/sharing ──────────────────────────

router = APIRouter(prefix="/v1/app/location")


class SharingIn(BaseModel):
    share_with: Optional[List[str]] = Field(None, max_length=4)
    notify_on_lookup: Optional[bool] = None
    # separate consent for the history (past days, times, map points)
    share_history: Optional[bool] = None
    # Only the administrator can change another person's setting.
    user_id: Optional[str] = Field(None, max_length=64)


async def _human(uid: str) -> bool:
    reg = await brain.registry()
    return (reg.get("users", {}).get(uid) or {}).get("kind", "human") == "human" \
        and uid in reg.get("users", {})


async def _is_admin(p: Principal) -> bool:
    """A PERSON administrator of the registry (authz, harness review #5). A
    token with scope `all` is a service: it never changes anybody's consent."""
    from . import authz
    return await authz.is_admin(p)


async def _target_for_settings(p: Principal, user_id: Optional[str]) -> str:
    uid = (user_id or "").strip().lower() or p.user_id
    if uid != p.user_id and not await _is_admin(p):
        raise ApiError(403, "location.not_yours",
                       "only the person (or an administrator) can change this setting")
    if not await _human(uid):
        raise ApiError(403, "location.not_personal", "location sharing exists only for personal profiles")
    return uid


async def _view(uid: str) -> Dict[str, Any]:
    s = await sharing(uid)
    try:
        has = await dawarich_conf(uid) is not None
    except ApiError:
        has = None   # registry unreachable: unknown
    return {**s, "targets": list(SHARE_TARGETS), "dawarich_connected": has,
            "recent_lookups": recent_lookups(uid, 10)}


@router.get("/sharing")
async def get_sharing(user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _view(await _target_for_settings(p, user_id))


@router.put("/sharing")
async def put_sharing(req: SharingIn, p: Principal = Depends(require_principal)):
    uid = await _target_for_settings(p, req.user_id)
    await set_sharing(uid, p.user_id, req.share_with, req.notify_on_lookup, req.share_history)
    if uid != p.user_id:
        # The administrator touched another person's consent: the person must
        # know, always (it is not a reading, there is no rate limit).
        from .notify import notify
        reg = await brain.registry()
        who = (reg.get("users", {}).get(p.user_id) or {}).get("display_name") or p.user_id
        state = "attivato" if (await sharing(uid))["share_with"] else "disattivato"
        await notify(uid, {"title": "Condivisione posizione",
                           "body": f"{who} ha {state} la condivisione della tua posizione con la famiglia."},
                     category="message", source="location")
    return await _view(uid)


def tz() -> ZoneInfo:
    return ZoneInfo(settings().timezone)
