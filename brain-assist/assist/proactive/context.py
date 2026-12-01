# SPDX-License-Identifier: AGPL-3.0-only
"""«Luoghi e tempi» of proactive ERI (SPEC §176): ERI knows where you are
going and what is next, without becoming server noise.

Two triggers, both deterministic (no LLM unless the person asks for it):

1. **Leave-time alerts.** Timed calendar events with a physical place in the
   next hours (`PROACTIVE_LEAVE_POLL_S`, a calendar read every 30 min): the
   travel time comes from the LOCAL Valhalla (`sources_to_targets`, one row),
   computed at T-90 min and once more shortly before leaving; ONE push
   «Parti alle 14:35» with a «Portami lì» link (`brain://navigate?…`). All-day
   and online events, events without a place, and events where the person
   already is are skipped.
2. **Place triggers.** The phone watches a short list of places (home, work,
   shops, the places of the next events: `GET /v1/proactive/geofences`) with
   the platform location in passive / low-power mode and calls
   `POST /v1/proactive/geofence-event {fence_id, transition}` on enter / exit.
   Rules: entering a shop with a non-empty shopping list → «Ricordati: …»;
   arriving home → a short summary only when there is something (deliveries
   in today's mail, someone of the household on the way home, tasks tagged
   «a casa»); leaving work with «avvisa chi è a casa» → the ETA kept for the
   household; nothing else.

Privacy: the server never receives coordinates from the phone, only a place id
and enter/exit. It keeps ONE overwritten state (which places the person is in
now, cleared on exit and after 12 h) and day counters — no visit history. The
configured places (name, address, coordinates from the geocoder) are settings,
like home. Leave alerts appear in the «Cosa ha fatto ERI oggi» log (they come
from the calendar); place triggers do not.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import time
import unicodedata
import uuid
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from .. import notify
from ..lang import localize
from ..errors import ApiError
from . import engine, rules, store
from . import prefs as pro_prefs

log = logging.getLogger("brain-assist.proactive.context")

BLOCK = "proactive_context"
KINDS = ("home", "work", "shop", "other")
MODES = ("auto", "bicycle", "pedestrian")
MODE_IT = {"auto": "in auto", "bicycle": "in bici", "pedestrian": "a piedi"}
DEFAULT_RADIUS = {"home": 150, "work": 150, "shop": 80, "other": 120, "event": 150}

DEFAULTS: Dict[str, Any] = {
    "leave_alerts": False,        # «parti alle …» before calendar events with a place
    "leave_margin_min": 10,       # minutes added to the travel time
    "leave_mode": "auto",         # how the person usually travels
    "place_triggers": False,      # the phone watches the places below
    "shop_reminders": True,       # entering a shop: the shopping list
    "home_summary": True,         # arriving home: deliveries, who is coming, tasks «a casa»
    "announce_return": False,     # leaving work: the household may see «X sta tornando»
    "llm_phrasing": False,        # one budgeted LLM line instead of the template
    "places": [],                 # [{id, name, kind, address, lat, lon, radius_m}]
}
LIMITS = {"leave_margin_min": (0, 60)}
RADIUS = (50, 1000)
PLACES_MAX = 20
BOOLS = ("leave_alerts", "place_triggers", "shop_reminders", "home_summary", "announce_return", "llm_phrasing")

ONLINE = re.compile(r"https?://|www\.|meet\.google|zoom\.us|teams\.microsoft|teams\.live|webex|whereby|jitsi"
                    r"|\b(online|on-line|videochiamata|video ?call|videoconferenza|visio(conf[ée]rence)?|remote"
                    r"|da remoto|telefonica|call)\b", re.I)
ONLINE_DESC = re.compile(r"meet\.google|zoom\.us/j|teams\.microsoft|teams\.live|webex\.com|whereby\.com|meet\.jit\.si",
                         re.I)
DELIVERY = re.compile(r"\b(in consegna|consegnat[oa]|consegna prevista|il tuo pacco|pacco|spedizion[ei]|spedit[oa]"
                      r"|corriere|ritiro|out for delivery|delivered|your package|shipped|livraison|livr[ée]|colis"
                      r"|exp[ée]di[ée])\b", re.I)
HOME_LABELS = {"a casa", "casa", "home", "@casa", "@home", "maison"}


def _num(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def cfg() -> Dict[str, float]:
    return {
        "poll_s": max(300.0, _num("PROACTIVE_LEAVE_POLL_S", 1800)),
        "lookahead_s": max(3600.0, _num("PROACTIVE_LEAVE_LOOKAHEAD_H", 6) * 3600),
        "first_s": max(1800.0, _num("PROACTIVE_LEAVE_FIRST_MIN", 90) * 60),
        "router_day": int(max(1, _num("PROACTIVE_ROUTER_DAY", 40))),
        "max_trip_min": int(max(10, _num("PROACTIVE_LEAVE_MAX_MIN", 180))),
    }


# ── settings ────────────────────────────────────────────────────────────────

def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return " ".join("".join(c for c in s if not unicodedata.combining(c)).casefold().split())


def _clean_place(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    name = " ".join(str(raw.get("name") or "").split())[:60]
    kind = raw.get("kind") if raw.get("kind") in KINDS else "other"
    pid = str(raw.get("id") or "")
    if not re.fullmatch(r"[a-z0-9]{6,32}", pid):
        pid = uuid.uuid4().hex[:10]
    out: Dict[str, Any] = {"id": pid, "name": name, "kind": kind,
                           "address": " ".join(str(raw.get("address") or "").split())[:200]}
    lat, lon = raw.get("lat"), raw.get("lon")
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and not isinstance(lat, bool) \
            and -90 <= lat <= 90 and -180 <= lon <= 180 and not (lat == 0 and lon == 0):
        out["lat"], out["lon"] = round(float(lat), 6), round(float(lon), 6)
    r = raw.get("radius_m")
    out["radius_m"] = int(max(RADIUS[0], min(RADIUS[1], r))) if isinstance(r, int) and not isinstance(r, bool) \
        else DEFAULT_RADIUS[kind]
    return out


def get(uid: str) -> Dict[str, Any]:
    raw = notify.user_section(uid, BLOCK)
    out = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    for k in BOOLS:
        if isinstance(raw.get(k), bool):
            out[k] = raw[k]
    m = raw.get("leave_margin_min")
    if isinstance(m, int) and not isinstance(m, bool):
        out["leave_margin_min"] = max(LIMITS["leave_margin_min"][0], min(LIMITS["leave_margin_min"][1], m))
    if raw.get("leave_mode") in MODES:
        out["leave_mode"] = raw["leave_mode"]
    places = [p for p in (_clean_place(x) for x in (raw.get("places") or [])[:PLACES_MAX]) if p and p.get("name")]
    out["places"] = places
    return out


async def geocode(address: str) -> Optional[Dict[str, Any]]:
    """An address the person typed → {lat, lon, label} (the existing geocoder,
    `NOMINATIM_URL`; tests replace it)."""
    from .. import osm
    return await osm.search(address)


async def put(uid: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    block: Dict[str, Any] = {}
    for k, v in (fields or {}).items():
        if v is None:
            continue
        if k in BOOLS:
            if not isinstance(v, bool):
                raise ApiError(422, f"context.{k}", f"{k} must be true or false")
            block[k] = v
        elif k in LIMITS:
            lo, hi = LIMITS[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise ApiError(422, f"context.{k}", f"{k}: an integer between {lo} and {hi}")
            block[k] = v
        elif k == "leave_mode":
            if v not in MODES:
                raise ApiError(422, "context.leave_mode", f"leave_mode: one of {', '.join(MODES)}")
            block[k] = v
        elif k == "places":
            block[k] = await _places(uid, v)
        else:
            raise ApiError(422, "context.unknown", f"unknown setting '{str(k)[:40]}'")
    if block:
        await notify.set_user_section(uid, BLOCK, block)
    return get(uid)


async def _places(uid: str, v: Any) -> List[Dict[str, Any]]:
    if not isinstance(v, list) or len(v) > PLACES_MAX:
        raise ApiError(422, "context.places", f"places: a list of at most {PLACES_MAX}")
    old = {p["id"]: p for p in get(uid)["places"]}
    out: List[Dict[str, Any]] = []
    for raw in v:
        p = _clean_place(raw)
        if p is None or not p["name"]:
            raise ApiError(422, "context.place", "every place needs a name")
        if isinstance(raw, dict) and raw.get("radius_m") is not None and (
                not isinstance(raw["radius_m"], int) or not RADIUS[0] <= raw["radius_m"] <= RADIUS[1]):
            raise ApiError(422, "context.radius", f"radius_m: between {RADIUS[0]} and {RADIUS[1]} metres")
        prev = old.get(p["id"])
        if "lat" not in p:
            if prev and prev.get("lat") is not None and prev.get("address") == p["address"]:
                p["lat"], p["lon"] = prev["lat"], prev["lon"]
            elif p["address"]:
                hit = await geocode(p["address"])
                if not hit:
                    raise ApiError(422, "context.place_not_found", f"address not found: {p['name']}")
                p["lat"], p["lon"] = round(float(hit["lat"]), 6), round(float(hit["lon"]), 6)
            else:
                raise ApiError(422, "context.place_address", f"{p['name']}: an address is needed")
        if any(q["id"] == p["id"] for q in out):
            p["id"] = uuid.uuid4().hex[:10]
        out.append(p)
    return out


def users() -> List[str]:
    return [u for u in notify.users_with_prefs() if notify.user_section(u, BLOCK)]


def active(uid: str, c: Optional[Dict[str, Any]] = None, p: Optional[Dict[str, Any]] = None) -> Dict[str, bool]:
    """What runs for this person: the server switch, the proactive master switch, the two triggers."""
    c = c or get(uid)
    p = p or pro_prefs.get(uid)
    on = engine.enabled() and bool(p.get("enabled"))
    return {"leave": on and bool(c["leave_alerts"]), "places": on and bool(c["place_triggers"])}


# ── counters (the noise measure) and the one overwritten state ─────────────

def _day(now: float) -> str:
    return engine._local(now).date().isoformat()


def counters(uid: str, now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    try:
        d = json.loads(store.cursor(uid, "ctx:counters") or "{}")
    except ValueError:
        d = {}
    if d.get("day") != _day(now):
        d = {"day": _day(now)}
    for k in ("fence_events", "router_calls", "geocodes", "pushes", "llm_calls", "calendar_reads"):
        d.setdefault(k, 0)
    return d


def count(uid: str, now: float, **inc: int) -> None:
    d = counters(uid, now)
    for k, n in inc.items():
        d[k] = int(d.get(k, 0)) + int(n)
    store.set_cursor(uid, "ctx:counters", json.dumps(d))


def _jget(uid: str, name: str, default: Any) -> Any:
    try:
        v = json.loads(store.cursor(uid, name) or "null")
    except ValueError:
        v = None
    return default if v is None else v


def _jset(uid: str, name: str, v: Any) -> None:
    store.set_cursor(uid, name, json.dumps(v, ensure_ascii=False))


WHERE_TTL_S = 12 * 3600


def where(uid: str, now: float) -> Dict[str, float]:
    """Places the person is in now: {fence_id: entered_at}; entries older than 12 h dropped."""
    w = _jget(uid, "ctx:where", {})
    return {k: float(v) for k, v in w.items() if isinstance(v, (int, float)) and now - float(v) < WHERE_TTL_S} \
        if isinstance(w, dict) else {}


# ── geometry, the router ───────────────────────────────────────────────────

def distance_m(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    r = 6371000.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


async def _route(a: Tuple[float, float], b: Tuple[float, float], mode: str) -> Optional[float]:
    """Seconds from a to b on the local Valhalla (one matrix cell); None =
    not configured, failed, or off the road graph. Tests replace it."""
    from ..config import settings
    from ..tools import valhalla
    if not settings().valhalla_url:
        return None
    payload = {"sources": [{"lat": round(a[0], 5), "lon": round(a[1], 5)}],
               "targets": [{"lat": round(b[0], 5), "lon": round(b[1], 5)}], "costing": mode}
    try:
        data = await valhalla._post("/sources_to_targets", payload, valhalla.MATRIX_TIMEOUT)
        t = ((data.get("sources_to_targets") or [[]])[0] or [{}])[0].get("time")
        return float(t) if t is not None else None
    except Exception as e:  # noqa: BLE001 - no route = no alert, never a crash of the tick
        log.warning("context: route failed (%s)", type(e).__name__)
        return None


async def travel_minutes(uid: str, a: Tuple[float, float], b: Tuple[float, float], mode: str,
                         now: float) -> Optional[int]:
    if counters(uid, now)["router_calls"] >= cfg()["router_day"]:
        log.warning("context: router budget of the day used for %s", uid)
        return None
    count(uid, now, router_calls=1)
    s = await _route(a, b, mode)
    return None if s is None else max(1, round(s / 60))


# ── the fences the phone watches ────────────────────────────────────────────

def _install_home() -> Optional[Dict[str, Any]]:
    from ..services_app import home
    h = home()
    return {"id": "home", "name": "Casa", "kind": "home", "lat": h["lat"], "lon": h["lon"],
            "radius_m": DEFAULT_RADIUS["home"]} if h else None


def home_of(c: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return next((p for p in c["places"] if p["kind"] == "home" and p.get("lat") is not None), None) \
        or _install_home()


def fences(uid: str, c: Optional[Dict[str, Any]] = None, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """The places the phone watches: the person's places (home: the install's
    when they set none), and the places of the next calendar events."""
    c = c or get(uid)
    now = time.time() if now is None else now
    out = [{k: p[k] for k in ("id", "name", "kind", "lat", "lon", "radius_m")}
           for p in c["places"] if p.get("lat") is not None]
    if not any(p["kind"] == "home" for p in out):
        h = _install_home()
        if h:
            out.insert(0, h)
    for ev in store.queued(uid, "calendar"):
        d = ev.get("data") or {}
        if not ev["key"].startswith("leave:") or d.get("lat") is None:
            continue
        if not 0 < float(d.get("start_ts") or 0) - now <= 24 * 3600:
            continue
        out.append({"id": "ev" + hashlib.sha1(ev["key"].encode()).hexdigest()[:10], "name": d.get("summary", "")[:60],
                    "kind": "event", "lat": d["lat"], "lon": d["lon"], "radius_m": DEFAULT_RADIUS["event"]})
    return out[:PLACES_MAX + 10]


def version(fs: List[Dict[str, Any]]) -> str:
    return hashlib.sha1(json.dumps(fs, sort_keys=True).encode()).hexdigest()[:12]


def geofences(uid: str, now: Optional[float] = None) -> Dict[str, Any]:
    c = get(uid)
    on = active(uid, c)["places"]
    fs = fences(uid, c, now) if on else []
    return {"active": on, "version": version(fs), "fences": fs, "sync_s": 6 * 3600}


# ── leave-time alerts ──────────────────────────────────────────────────────

def is_online(ev: Dict[str, Any]) -> bool:
    return bool(ONLINE.search(ev.get("location") or "")) or bool(ONLINE_DESC.search(ev.get("description") or ""))


def _match_place(c: Dict[str, Any], location: str) -> Optional[Dict[str, Any]]:
    """An event whose place is one of the person's places («Studio», «casa»)."""
    f = _fold(location)
    for p in c["places"]:
        if p.get("lat") is not None and (f == _fold(p["name"]) or (p["address"] and f == _fold(p["address"]))):
            return p
    if f in ("casa", "a casa", "home", "maison"):
        return home_of(c)
    return None


async def _geocode_event(uid: str, c: Dict[str, Any], location: str, now: float) -> Optional[Tuple[float, float]]:
    p = _match_place(c, location)
    if p:
        return p["lat"], p["lon"]
    k = hashlib.sha1(_fold(location).encode()).hexdigest()[:16]
    cache = _jget(uid, "ctx:geocache", {})
    cache = cache if isinstance(cache, dict) else {}
    hit = cache.get(k)
    if isinstance(hit, list) and len(hit) == 3 and now - hit[2] < 30 * 86400:
        return (hit[0], hit[1]) if hit[0] is not None else None
    count(uid, now, geocodes=1)
    try:
        g = await geocode(location)
    except Exception:  # noqa: BLE001 - a geocoder failure = no alert for that event
        g = None
    val = [round(float(g["lat"]), 6), round(float(g["lon"]), 6), now] if g else [None, None, now]
    cache[k] = val
    if len(cache) > 200:
        cache = dict(sorted(cache.items(), key=lambda kv: kv[1][2])[-150:])
    _jset(uid, "ctx:geocache", cache)
    return (val[0], val[1]) if g else None


async def scan_calendar(uid: str, c: Dict[str, Any], now: float) -> int:
    """The next hours of the calendar → one queued `leave:` event per timed
    event with a physical place. No LLM, no router (that comes at T-90)."""
    from .. import brain
    tz = engine._tz()
    today = engine._local(now).date()
    count(uid, now, calendar_reads=1)
    try:
        d = await brain.calendar_events(uid, today.isoformat(), (today + timedelta(days=2)).isoformat())
    except ApiError:
        return 0
    k = cfg()
    n = 0
    known = {e["key"] for e in store.day_events(uid, now - 86400, now + 1)} | \
        {e["key"] for e in store.queued(uid, "calendar")}
    for ev in d.get("events") or []:
        if ev.get("all_day") or not str(ev.get("location") or "").strip():
            continue
        start = rules._dt(ev.get("start") or "", tz)
        if start is None or not 0 < start.timestamp() - now <= k["lookahead_s"]:
            continue
        key = f"leave:{str(ev.get('uid') or ev.get('summary'))[:120]}|{start.isoformat()}"
        summary = " ".join(str(ev.get("summary") or "Appuntamento").split())[:80]
        loc = " ".join(str(ev.get("location")).split())[:200]
        title = f"Partenza per «{summary}» delle {start.strftime('%H:%M')}"
        if key in known:
            continue
        known.add(key)
        if is_online(ev):
            store.ingest(uid, "calendar", key, title, "", status="dropped", rule="evento online", now=now)
            continue
        dest = await _geocode_event(uid, c, loc, now)
        if dest is None:
            store.ingest(uid, "calendar", key, title, "", status="dropped", rule="luogo non trovato", now=now)
            continue
        data = {"summary": summary, "location": loc, "start_ts": start.timestamp(), "lat": dest[0],
                "lon": dest[1], "stage": 1}
        store.ingest(uid, "calendar", key, title, "", status="queued", rule="partenza", data=data,
                     due=max(now, start.timestamp() - k["first_s"]), now=now)
        n += 1
    return n


async def origin(uid: str, c: Dict[str, Any], now: float) -> Optional[Dict[str, Any]]:
    """Where the person leaves from, unattended: the place the phone says they
    are in, else their last Dawarich point, else home. None = unknown."""
    inside = where(uid, now)
    if inside:
        fs = {f["id"]: f for f in fences(uid, c, now)}
        for fid, _ in sorted(inside.items(), key=lambda kv: -kv[1]):
            f = fs.get(fid)
            if f and f["kind"] != "event":
                return {"lat": f["lat"], "lon": f["lon"], "label": f["name"], "inside": set(inside)}
    try:
        from ..here import _dawarich
        h = await _dawarich(uid)
    except Exception:  # noqa: BLE001 - Dawarich down = fall back to home
        h = None
    if h is not None:
        return {"lat": h.lat, "lon": h.lon, "label": "ultima posizione", "inside": set(inside)}
    hm = home_of(c)
    if hm:
        return {"lat": hm["lat"], "lon": hm["lon"], "label": "Casa", "inside": set(inside)}
    return None


def nav_link(lat: float, lon: float, label: str) -> str:
    return f"brain://navigate?lat={lat:.6f}&lon={lon:.6f}&label={quote(label[:60], safe='')}"


def leave_text(d: Dict[str, Any], minutes: int, margin: int, mode: str, leave_at: float, now: float) -> Tuple[str, str]:
    tz = engine._tz()
    from datetime import datetime
    start = datetime.fromtimestamp(d["start_ts"], tz).strftime("%H:%M")
    when = datetime.fromtimestamp(leave_at, tz).strftime("%H:%M")
    place = d["location"].split(",")[0][:60]
    trip = f"{minutes} min {MODE_IT.get(mode, 'in auto')}" + (f" + {margin} di margine" if margin else "")
    if leave_at <= now + 60:
        late = round((now - leave_at) / 60)
        title = "Parti adesso" if late <= 1 else f"Parti adesso: sei in ritardo di {late} min"
    else:
        title = f"Parti alle {when}"
    return title, f"Per «{d['summary']}» alle {start} a {place}: {trip}."


async def _phrase(uid: str, title: str, body: str, now: float) -> Tuple[str, str]:
    """Optional: one budgeted LLM line (flag `llm_phrasing`). The template
    stays when the budget is used, a person is being answered, or it fails."""
    p = pro_prefs.get(uid)
    if engine.budget(uid, p, now)["left"] <= 0 or engine.gpu_busy():
        return title, body
    count(uid, now, llm_calls=1)
    out = await engine.call(uid, "leave_phrase",
                            localize("Rewrite this reminder as ONE short, friendly <<language>> sentence. Keep every time, place "
                            "and number exactly. Reply as JSON {\"text\": ...}."),
                            f"{title}. {body}", {"type": "object", "additionalProperties": False,
                                                 "required": ["text"], "properties": {"text": {"type": "string"}}},
                            80, 1, now=now)
    text = " ".join(str((out or {}).get("text") or "").split())[:240]
    return (title, text) if text else (title, body)


async def check_leave(uid: str, c: Dict[str, Any], now: float) -> Dict[str, int]:
    out = {"leave_checked": 0, "leave_pushed": 0}
    k = cfg()
    for ev in store.due(uid, now, "calendar"):
        if not ev["key"].startswith("leave:"):
            continue
        out["leave_checked"] += 1
        d = dict(ev.get("data") or {})
        start = float(d.get("start_ts") or 0)
        if start <= now:
            store.finish(ev["id"], "dropped", "l'evento è già iniziato", rule="passato", now=now)
            continue
        fid = "ev" + hashlib.sha1(ev["key"].encode()).hexdigest()[:10]
        o = await origin(uid, c, now)
        if o is None:
            store.finish(ev["id"], "failed", "non so da dove parti: imposta casa in «Luoghi e tempi»", now=now)
            continue
        dest = (float(d["lat"]), float(d["lon"]))
        if fid in o["inside"] or distance_m((o["lat"], o["lon"]), dest) < 300:
            store.finish(ev["id"], "done", "sei già sul posto: nessun avviso", now=now)
            continue
        mode = c["leave_mode"]
        minutes = await travel_minutes(uid, (o["lat"], o["lon"]), dest, mode, now)
        if minutes is None:
            if d.get("stage", 1) == 1 and start - 30 * 60 > now:
                d["stage"] = 2
                store.set_data(ev["id"], d)
                store.note(ev["id"], "percorso non calcolato: riprovo più tardi", start - 30 * 60)
            else:
                store.finish(ev["id"], "failed", "percorso non calcolato (router locale non disponibile)", now=now)
            continue
        if minutes > k["max_trip_min"]:
            store.finish(ev["id"], "dropped", f"viaggio di {minutes} min: troppo lungo per un avviso",
                         rule="troppo lontano", now=now)
            continue
        margin = int(c["leave_margin_min"])
        leave_at = start - (minutes + margin) * 60
        refresh = min(start - 30 * 60, leave_at - 15 * 60)
        if d.get("stage", 1) == 1 and refresh > now + 5 * 60:
            d.update({"stage": 2, "minutes": minutes})
            store.set_data(ev["id"], d)
            store.note(ev["id"], f"{minutes} min {MODE_IT.get(mode, '')} da {o['label']}: ricontrollo più tardi",
                       refresh)
            continue
        title, body = leave_text(d, minutes, margin, mode, leave_at, now)
        if c.get("llm_phrasing"):
            title, body = await _phrase(uid, title, body, now)
        res = await notify.notify(uid, {"title": title, "body": body,
                                        "deep_link": nav_link(dest[0], dest[1], d["location"].split(",")[0])},
                                  category="reminder", source="proactive:leave")
        count(uid, now, pushes=1)
        when = engine._local(leave_at).strftime("%H:%M")
        store.finish(ev["id"], "done", f"avvisato: parti alle {when} ({minutes} min da {o['label']})",
                     notified=res.delivered, now=now)
        out["leave_pushed"] += 1
    return out


async def tick(uid: str, now: float) -> Dict[str, Any]:
    """One tick for a person (called by the proactive engine): the calendar
    every `poll_s`, the due leave checks. Sqlite reads otherwise."""
    c = get(uid)
    on = active(uid, c)
    out: Dict[str, Any] = {}
    if not on["leave"]:
        return out
    if engine._due_poll(uid, "leave", cfg()["poll_s"], now):
        out["leave_new"] = await scan_calendar(uid, c, now)
    out.update(await check_leave(uid, c, now))
    return out


# ── place triggers (the rule engine) ───────────────────────────────────────

DEBOUNCE_S = 120
SHOP_COOLDOWN_S = 3 * 3600
HOME_COOLDOWN_S = 2 * 3600
SHORT_TRIP_S = 20 * 60
RETURN_TTL_S = 3 * 3600


async def shopping_items(uid: str) -> List[str]:
    """Unchecked items of the shopping list (Mealie via ERI Chef, else a task
    list called «spesa»). Tests replace it."""
    try:
        from ..tasks import shopping
        d = await shopping._call(engine.principal(uid), "GET", "")
        items = [str(i.get("text") or i.get("food") or "").strip() for i in (d.get("items") or [])
                 if isinstance(i, dict) and not i.get("checked")]
        return [x for x in items if x]
    except ApiError:
        pass
    try:
        from ..tasks import service
        tctx = await service.for_user(uid)
        lists = await tctx.backend.lists()
        tl = next((x for x in lists if _fold(x.name) in ("spesa", "lista della spesa", "shopping", "courses")), None)
        if tl is None:
            return []
        return [t.title for t in await tctx.backend.tasks(tl.id) if not t.done]
    except Exception:  # noqa: BLE001 - no list = nothing to remind
        return []


async def home_tasks(uid: str) -> List[str]:
    """Open tasks tagged «a casa». Tests replace it."""
    try:
        from ..tasks import service
        tctx = await service.for_user(uid)
        _, tasks = await service.all_tasks(tctx)
    except Exception:  # noqa: BLE001
        return []
    return [t.title for t in tasks if not t.done and any(_fold(lb) in HOME_LABELS for lb in t.labels)]


def deliveries(uid: str, now: float) -> List[str]:
    """Delivery notices among the mail proactive ERI saw today (rules only)."""
    out: List[str] = []
    for e in store.day_events(uid, engine.day_start(now), now + 1):
        if e["source"] != "mail":
            continue
        subj = (e.get("data") or {}).get("subject") or e["title"]
        if DELIVERY.search(subj) and subj not in out:
            out.append(subj[:90])
    return out[:3]


async def household(uid: str) -> List[Tuple[str, str]]:
    """(user_id, display name) of the people who share a group with `uid`."""
    from .. import brain
    try:
        reg = (await brain.registry()).get("users") or {}
    except ApiError:
        return []
    me = reg.get(uid) or {}
    groups = {str(g).lower() for g in me.get("memberships") or []}
    if not groups:
        return []
    return [(u, str(v.get("display_name") or u)) for u, v in reg.items()
            if u != uid and v.get("kind", "human") == "human"
            and groups.intersection(str(g).lower() for g in v.get("memberships") or [])]


async def returning(uid: str, now: float) -> List[str]:
    lines = []
    for other, name in await household(uid):
        r = _jget(other, "ctx:return", None)
        if not isinstance(r, dict) or now - float(r.get("since") or 0) > RETURN_TTL_S:
            continue
        if not get(other)["announce_return"]:
            continue
        tz = engine._tz()
        from datetime import datetime
        since = datetime.fromtimestamp(float(r["since"]), tz).strftime("%H:%M")
        eta = r.get("eta")
        lines.append(f"{name} ha lasciato il lavoro alle {since}"
                     + (f", a casa verso le {datetime.fromtimestamp(float(eta), tz).strftime('%H:%M')}" if eta else "")
                     + ".")
    return lines


def _cool(uid: str, name: str, every: float, now: float) -> bool:
    """True (and remembered) when `name` has not fired in the last `every` seconds."""
    last = store.cursor(uid, f"ctx:last:{name}")
    if last is not None and now - float(last) < every:
        return False
    store.set_cursor(uid, f"ctx:last:{name}", str(now))
    return True


def _list_line(items: List[str], n: int = 6) -> str:
    head = ", ".join(items[:n])
    return head + (f" e altre {len(items) - n}" if len(items) > n else "")


async def on_fence(uid: str, fence_id: str, transition: str, now: Optional[float] = None) -> Dict[str, Any]:
    """One enter / exit from the phone. Returns `{handled, version}`:
    `handled` = the rule that sent something, or why nothing was sent."""
    now = time.time() if now is None else now
    c = get(uid)
    p = pro_prefs.get(uid)
    if not active(uid, c, p)["places"]:
        return {"handled": None, "reason": "off", "version": version([])}
    fs = fences(uid, c, now)
    ver = version(fs)
    f = next((x for x in fs if x["id"] == fence_id), None)
    if f is None:
        return {"handled": None, "reason": "unknown_fence", "version": ver}
    if not _cool(uid, f"{fence_id}:{transition}", DEBOUNCE_S, now):
        return {"handled": None, "reason": "repeat", "version": ver}
    count(uid, now, fence_events=1)
    w = where(uid, now)
    prev_exit = store.cursor(uid, f"ctx:exit:{fence_id}")
    if transition == "enter":
        w[fence_id] = now
    else:
        w.pop(fence_id, None)
        store.set_cursor(uid, f"ctx:exit:{fence_id}", str(now))
    _jset(uid, "ctx:where", w)
    kind = f["kind"]
    local = engine._local(now)
    quiet = rules.in_quiet(local, p["quiet_start"], p["quiet_end"])

    if kind == "event" and transition == "enter":
        for ev in store.queued(uid, "calendar"):
            if "ev" + hashlib.sha1(ev["key"].encode()).hexdigest()[:10] == fence_id:
                store.finish(ev["id"], "done", "sei già sul posto: nessun avviso", now=now)
        return {"handled": "event_reached", "version": version(fences(uid, c, now))}

    if kind == "work" and transition == "exit" and c["announce_return"]:
        hm = home_of(c)
        eta = None
        if hm:
            m = await travel_minutes(uid, (f["lat"], f["lon"]), (hm["lat"], hm["lon"]), c["leave_mode"], now)
            eta = now + m * 60 if m else None
        _jset(uid, "ctx:return", {"since": now, "eta": eta})
        return {"handled": "return_announced", "version": ver}

    if kind == "home" and transition == "enter":
        _jset(uid, "ctx:return", None)
    if quiet:
        return {"handled": None, "reason": "quiet", "version": ver}

    if kind == "shop" and transition == "enter" and c["shop_reminders"]:
        if not _cool(uid, f"shop:{fence_id}", SHOP_COOLDOWN_S, now):
            return {"handled": None, "reason": "cooldown", "version": ver}
        items = await shopping_items(uid)
        if not items:
            return {"handled": None, "reason": "empty_list", "version": ver}
        await notify.notify(uid, {"title": f"Ricordati la spesa: {f['name']}",
                                  "body": f"Sulla lista: {_list_line(items)}.",
                                  "deep_link": "brain://tasks/list/spesa"},
                            category="reminder", source="proactive:place")
        count(uid, now, pushes=1)
        return {"handled": "shopping", "version": ver}

    if kind == "home" and transition == "enter" and c["home_summary"]:
        if prev_exit is not None and now - float(prev_exit) < SHORT_TRIP_S:
            return {"handled": None, "reason": "short_trip", "version": ver}
        if not _cool(uid, "home", HOME_COOLDOWN_S, now):
            return {"handled": None, "reason": "cooldown", "version": ver}
        lines: List[str] = []
        parcels = deliveries(uid, now)
        if parcels:
            lines.append("Pacchi: " + "; ".join(f"«{x}»" for x in parcels) + ".")
        lines += await returning(uid, now)
        todo = await home_tasks(uid)
        if todo:
            lines.append("Da fare a casa: " + _list_line(todo, 3) + ".")
        if not lines:
            return {"handled": None, "reason": "nothing_to_say", "version": ver}
        await notify.notify(uid, {"title": "Sei a casa", "body": "\n".join(lines)},
                            category="reminder", source="proactive:place")
        count(uid, now, pushes=1)
        return {"handled": "home_summary", "version": ver}
    return {"handled": None, "reason": "no_rule", "version": ver}
