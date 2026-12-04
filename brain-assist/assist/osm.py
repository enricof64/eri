# SPDX-License-Identifier: AGPL-3.0-only
"""OpenStreetMap services for `nearby_places` (SPEC §40.3): Overpass for the
places, Nominatim for addresses, OSRM (optional) for travel times.

Every endpoint is configurable, so an install can keep coordinates on its
own machines:

- `OVERPASS_URL`  (default the public https://overpass-api.de/api/interpreter)
- `NOMINATIM_URL` (default the public https://nominatim.openstreetmap.org;
  empty = no reverse/forward geocoding)
- `OSRM_URL`      (default empty = travel times estimated from the distance)
- `OSM_USER_AGENT`, `NOMINATIM_EMAIL`: who we are, as the public services'
  usage policies ask (https://operations.osmfoundation.org/policies/nominatim/).

Nominatim's policy: at most 1 request per second (a process-wide lock), a
real User-Agent, cached results. The caches follow the privacy rule of
here.py: a lookup made from the caller's position lives in the turn
(`ToolContext.here["osm"]`), never in the process; only forward lookups of a
place NAME ("stazione di Lione") are cached process-wide.

Nothing here logs coordinates; errors are logged by kind only.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

from . import http
from .lang import default_lang

log = logging.getLogger("brain-assist.osm")

DEFAULT_OVERPASS = "https://overpass-api.de/api/interpreter"
DEFAULT_NOMINATIM = "https://nominatim.openstreetmap.org"
DEFAULT_UA = "second-brain-eri/1.0 (self-hosted personal assistant; nearby_places)"


def overpass_url() -> str:
    v = os.getenv("OVERPASS_URL")
    return (DEFAULT_OVERPASS if v is None else v).strip()


def nominatim_url() -> str:
    v = os.getenv("NOMINATIM_URL")
    return (DEFAULT_NOMINATIM if v is None else v).strip().rstrip("/")


def osrm_url() -> str:
    return (os.getenv("OSRM_URL") or "").strip().rstrip("/")


def user_agent() -> str:
    return (os.getenv("OSM_USER_AGENT") or "").strip() or DEFAULT_UA


def _headers() -> Dict[str, str]:
    return {"User-Agent": user_agent(), "Accept": "application/json",
            "Accept-Language": os.getenv("OSM_LANGUAGE") or f"{default_lang()},en"}


# ── categories ─────────────────────────────────────────────────────────────
# category -> Overpass tag filters (any of them). Italian words the model or
# the person may use are aliases.

CATEGORIES: Dict[str, List[str]] = {
    "restaurant": ['["amenity"="restaurant"]'],
    "fast_food": ['["amenity"="fast_food"]'],
    "cafe": ['["amenity"="cafe"]'],
    "bar": ['["amenity"~"^(bar|pub|cafe)$"]'],
    "pub": ['["amenity"="pub"]'],
    "ice_cream": ['["amenity"="ice_cream"]', '["shop"="ice_cream"]'],
    "bakery": ['["shop"~"^(bakery|pastry)$"]'],
    "pharmacy": ['["amenity"="pharmacy"]'],
    "supermarket": ['["shop"~"^(supermarket|convenience|greengrocer)$"]'],
    "fuel": ['["amenity"="fuel"]'],
    "ev_charging": ['["amenity"="charging_station"]'],
    "atm": ['["amenity"="atm"]', '["amenity"="bank"]["atm"="yes"]'],
    "bank": ['["amenity"="bank"]'],
    "hospital": ['["amenity"="hospital"]', '["healthcare"="hospital"]'],
    "doctor": ['["amenity"~"^(doctors|clinic)$"]'],
    "dentist": ['["amenity"="dentist"]'],
    "veterinary": ['["amenity"="veterinary"]'],
    "parking": ['["amenity"="parking"]["access"!~"^(private|no|customers)$"]'],
    "bicycle_parking": ['["amenity"="bicycle_parking"]'],
    "post_office": ['["amenity"="post_office"]'],
    "toilets": ['["amenity"="toilets"]'],
    "drinking_water": ['["amenity"="drinking_water"]'],
    "hotel": ['["tourism"~"^(hotel|guest_house|hostel)$"]'],
    "museum": ['["tourism"="museum"]'],
    "playground": ['["leisure"="playground"]'],
    "park": ['["leisure"="park"]'],
    "tobacco": ['["shop"="tobacco"]'],
    "newsagent": ['["shop"~"^(newsagent|kiosk)$"]'],
    "hairdresser": ['["shop"="hairdresser"]'],
    "laundry": ['["shop"~"^(laundry|dry_cleaning)$"]'],
    "train_station": ['["railway"="station"]', '["public_transport"="station"]["train"="yes"]'],
    "bus_stop": ['["highway"="bus_stop"]'],
}

ALIASES: Dict[str, Tuple[str, str]] = {
    # word -> (category, cuisine)
    "ristorante": ("restaurant", ""), "ristoranti": ("restaurant", ""), "trattoria": ("restaurant", ""),
    "osteria": ("restaurant", ""), "pizzeria": ("restaurant", "pizza"), "pizza": ("restaurant", "pizza"),
    "sushi": ("restaurant", "sushi"), "mangiare": ("restaurant", ""), "food": ("restaurant", ""),
    "kebab": ("fast_food", "kebab"), "burger": ("fast_food", "burger"), "fast food": ("fast_food", ""),
    "caffè": ("cafe", ""), "caffe": ("cafe", ""), "coffee": ("cafe", ""), "café": ("cafe", ""),
    "gelateria": ("ice_cream", ""), "gelato": ("ice_cream", ""),
    "panetteria": ("bakery", ""), "forno": ("bakery", ""), "pasticceria": ("bakery", ""),
    "boulangerie": ("bakery", ""),
    "farmacia": ("pharmacy", ""), "farmacie": ("pharmacy", ""), "pharmacie": ("pharmacy", ""),
    "supermercato": ("supermarket", ""), "alimentari": ("supermarket", ""), "spesa": ("supermarket", ""),
    "benzinaio": ("fuel", ""), "distributore": ("fuel", ""), "benzina": ("fuel", ""), "gas": ("fuel", ""),
    "colonnina": ("ev_charging", ""), "ricarica": ("ev_charging", ""), "charging": ("ev_charging", ""),
    "bancomat": ("atm", ""), "banca": ("bank", ""),
    "ospedale": ("hospital", ""), "pronto soccorso": ("hospital", ""), "medico": ("doctor", ""),
    "dentista": ("dentist", ""), "veterinario": ("veterinary", ""),
    "parcheggio": ("parking", ""), "parking": ("parking", ""), "posta": ("post_office", ""),
    "ufficio postale": ("post_office", ""), "bagno": ("toilets", ""), "wc": ("toilets", ""),
    "fontanella": ("drinking_water", ""), "albergo": ("hotel", ""), "museo": ("museum", ""),
    "parco giochi": ("playground", ""), "parco": ("park", ""), "tabaccheria": ("tobacco", ""),
    "tabacchi": ("tobacco", ""), "edicola": ("newsagent", ""), "parrucchiere": ("hairdresser", ""),
    "lavanderia": ("laundry", ""), "stazione": ("train_station", ""), "fermata": ("bus_stop", ""),
}


def resolve_category(raw: str, cuisine: str = "") -> Tuple[str, str]:
    """(category, cuisine) from what the model passed; ("", "") = unknown."""
    s = (raw or "").strip().lower().replace("-", "_")
    c = (cuisine or "").strip().lower()
    if s in CATEGORIES:
        return s, c
    s2 = s.replace("_", " ")
    if s2 in ALIASES:
        cat, cu = ALIASES[s2]
        return cat, c or cu
    return "", c


_CUISINE_OK = re.compile(r"^[a-z_ ;-]{2,40}$")


def overpass_query(cat: str, lat: float, lon: float, radius_m: int, cuisine: str = "",
                   name: str = "", max_results: int = 80) -> str:
    """The Overpass QL for one category around a point. User words only get
    in as a vetted cuisine (letters) and an escaped, case-insensitive name."""
    extra = ""
    cu = (cuisine or "").strip().lower().replace(" ", "_")
    if cu and _CUISINE_OK.match(cu):
        extra += f'["cuisine"~"(^|;){cu}($|;)",i]'
    # letters, digits, spaces, apostrophes only: nothing that means something
    # to a regex or to an Overpass string (no escaping to get wrong)
    nm = " ".join(re.sub(r"[^\w' ]", " ", name or "", flags=re.U).replace("_", " ").split())[:40]
    if nm:
        extra += f'["name"~"{nm}",i]'
    around = f"(around:{int(radius_m)},{lat:.4f},{lon:.4f})"       # 4 decimals = ~11 m: a POI search needs no more
    sel = "".join(f"nwr{f}{extra}{around};" for f in CATEGORIES[cat])
    return f"[out:json][timeout:10];({sel});out center tags {int(max_results)};"


# ── places ─────────────────────────────────────────────────────────────────

@dataclass
class Place:
    osm_type: str
    osm_id: int
    lat: float
    lon: float
    name: str
    tags: Dict[str, str] = field(default_factory=dict)
    distance_m: float = 0.0

    @property
    def address(self) -> str:
        t = self.tags
        street = t.get("addr:street") or t.get("addr:place") or ""
        if street and t.get("addr:housenumber"):
            street = f"{street} {t['addr:housenumber']}"
        city = t.get("addr:city") or ""
        return ", ".join(x for x in (street, city) if x)

    @property
    def kind(self) -> str:
        t = self.tags
        cu = (t.get("cuisine") or "").replace("_", " ").replace(";", ", ")
        return cu or t.get("amenity") or t.get("shop") or t.get("tourism") or t.get("leisure") or ""


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine, metres."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def parse_overpass(data: Any, lat: float, lon: float) -> List[Place]:
    """Overpass JSON -> places with a name (or a useful unnamed kind), by distance."""
    out: List[Place] = []
    seen = set()
    for el in (data or {}).get("elements") or []:
        if not isinstance(el, dict):
            continue
        tags = {str(k): str(v) for k, v in (el.get("tags") or {}).items()}
        if "lat" in el and "lon" in el:
            plat, plon = el.get("lat"), el.get("lon")
        else:
            c = el.get("center") or {}
            plat, plon = c.get("lat"), c.get("lon")
        try:
            plat, plon = float(plat), float(plon)
        except (TypeError, ValueError):
            continue
        name = tags.get("name:it") or tags.get("name") or tags.get("brand") or tags.get("operator") or ""
        key = (name.lower(), round(plat, 4), round(plon, 4))
        if key in seen:
            continue
        seen.add(key)
        try:
            oid = int(el.get("id"))
        except (TypeError, ValueError):
            continue
        out.append(Place(str(el.get("type") or "node"), oid, plat, plon, name, tags,
                         distance_m(lat, lon, plat, plon)))
    out.sort(key=lambda p: p.distance_m)
    return out


class OsmError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code, self.message = code, message


async def overpass(query: str, timeout: float = 12.0) -> Any:
    url = overpass_url()
    if not url:
        raise OsmError("overpass.off", "OVERPASS_URL non configurato")
    try:
        r = await http.client().post(url, data={"data": query}, headers=_headers(), timeout=timeout)
    except httpx.TimeoutException:
        raise OsmError("overpass.timeout", "Overpass non risponde")
    except httpx.HTTPError as e:
        raise OsmError("overpass.unreachable", f"Overpass irraggiungibile ({type(e).__name__})")
    if r.status_code in (429, 504):
        raise OsmError("overpass.busy", "Overpass è sovraccarico, riprova tra poco")
    if r.status_code >= 400:
        raise OsmError("overpass.error", f"Overpass HTTP {r.status_code}")
    try:
        return r.json()
    except ValueError:
        raise OsmError("overpass.error", "risposta di Overpass non JSON")


# ── Nominatim (1 request/s, process-wide) ──────────────────────────────────

_NOM_LOCK = asyncio.Lock()
_NOM_LAST = [0.0]
NOM_MIN_INTERVAL_S = 1.1
_FWD: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
FWD_TTL_S = 24 * 3600


async def _nominatim(path: str, params: Dict[str, Any]) -> Any:
    base = nominatim_url()
    if not base:
        return None
    p = {"format": "jsonv2", **params}
    email = (os.getenv("NOMINATIM_EMAIL") or "").strip()
    if email:
        p["email"] = email
    async with _NOM_LOCK:
        wait = NOM_MIN_INTERVAL_S - (time.monotonic() - _NOM_LAST[0])
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            r = await http.client().get(f"{base}{path}", params=p, headers=_headers(), timeout=6)
        except httpx.HTTPError as e:
            log.warning("nominatim %s failed: %s", path, type(e).__name__)
            return None
        finally:
            _NOM_LAST[0] = time.monotonic()
    if r.status_code != 200:
        log.warning("nominatim %s HTTP %s", path, r.status_code)
        return None
    try:
        return r.json()
    except ValueError:
        return None


def _label(addr: Dict[str, Any], name: str = "") -> str:
    road = addr.get("road") or addr.get("pedestrian") or addr.get("square") or ""
    if road and addr.get("house_number"):
        road = f"{road} {addr['house_number']}"
    area = addr.get("suburb") or addr.get("neighbourhood") or addr.get("quarter") or ""
    city = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or ""
    parts: List[str] = []
    for v in (name, road, area, city):
        if v and v not in parts:
            parts.append(v)
    return ", ".join(parts[:3])


async def reverse(lat: float, lon: float, cache: Optional[Dict[str, Any]] = None,
                  zoom: int = 18) -> Optional[Dict[str, str]]:
    """{label, city, country_code} of a point, or None. `cache` is the turn's."""
    key = f"rev:{zoom}"
    if cache is not None and key in cache:
        return cache[key]
    # The public Nominatim sees this point (docs/privacy-and-security.md, outbound table): only as precise as the
    # level asked for. A house number (zoom >= 17) needs ~11 m; a street 4-5 decimals less; a district less still.
    nd = 4 if zoom >= 17 else (3 if zoom >= 14 else 2)
    d = await _nominatim("/reverse", {"lat": f"{lat:.{nd}f}", "lon": f"{lon:.{nd}f}", "zoom": zoom,
                                      "addressdetails": 1})
    out = None
    if isinstance(d, dict) and not d.get("error"):
        addr = d.get("address") or {}
        out = {"label": _label(addr, d.get("name") or ""),
               "city": addr.get("city") or addr.get("town") or addr.get("village") or "",
               "country_code": (addr.get("country_code") or "").lower()}
    if cache is not None:
        cache[key] = out
    return out


async def search(query: str) -> Optional[Dict[str, Any]]:
    """A place NAME -> {lat, lon, label} (cached 24 h: a name is not a position)."""
    q = " ".join((query or "").split())[:120]
    if not q:
        return None
    k = q.lower()
    hit = _FWD.get(k)
    if hit and hit[0] > time.time():
        return hit[1]
    d = await _nominatim("/search", {"q": q, "limit": 1, "addressdetails": 1})
    out = None
    if isinstance(d, list) and d:
        try:
            out = {"lat": float(d[0]["lat"]), "lon": float(d[0]["lon"]),
                   "label": d[0].get("display_name", "").split(",")[0].strip() or q,
                   "country_code": ((d[0].get("address") or {}).get("country_code") or "").lower()}
        except (KeyError, TypeError, ValueError):
            out = None
    if len(_FWD) > 500:
        _FWD.clear()
    _FWD[k] = (time.time() + FWD_TTL_S, out)
    return out


async def search_places(query: str, limit: int = 3) -> List[Dict[str, Any]]:
    """A place NAME -> up to `limit` raw Nominatim hits with address details and the OSM extra tags (phone, website,
    opening hours). Read-only; the text is external content, so callers must clean it before showing it. [] when the
    service is off, slow or answers nothing. Not cached: the person asked for it with a tap."""
    q = " ".join((query or "").split())[:120]
    if not q:
        return []
    d = await _nominatim("/search", {"q": q, "limit": max(1, min(int(limit), 5)), "addressdetails": 1, "extratags": 1})
    return [x for x in d if isinstance(x, dict)] if isinstance(d, list) else []


# ── travel time ────────────────────────────────────────────────────────────

WALK_KMH, DRIVE_KMH = 4.8, 30.0
WALK_DETOUR, DRIVE_DETOUR = 1.3, 1.4


def estimate_minutes(dist_m: float, mode: str) -> int:
    """Straight line x a detour factor at a city speed: an estimate, said so."""
    if mode == "drive":
        return max(1, round(dist_m * DRIVE_DETOUR / 1000 / DRIVE_KMH * 60))
    return max(1, round(dist_m * WALK_DETOUR / 1000 / WALK_KMH * 60))


async def osrm_minutes(lat: float, lon: float, places: List[Place], mode: str) -> Optional[List[int]]:
    """Route durations from OSRM's table service, when `OSRM_URL` is set."""
    base = osrm_url()
    if not base or not places:
        return None
    profile = "driving" if mode == "drive" else "foot"
    coords = ";".join([f"{lon:.5f},{lat:.5f}"] + [f"{p.lon:.5f},{p.lat:.5f}" for p in places])
    try:
        r = await http.client().get(f"{base}/table/v1/{profile}/{coords}",
                                    params={"sources": "0", "annotations": "duration"},
                                    headers=_headers(), timeout=4)
        d = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        return None
    row = ((d or {}).get("durations") or [[]])[0]
    if d.get("code") != "Ok" or len(row) != len(places) + 1:
        return None
    try:
        return [max(1, round(float(s) / 60)) for s in row[1:]]
    except (TypeError, ValueError):
        return None


# ── links ──────────────────────────────────────────────────────────────────

def _q(s: str) -> str:
    from urllib.parse import quote
    return quote(s or "", safe="")


def links(p: Place) -> Dict[str, str]:
    """Open the place in the person's maps app: `geo:` (whatever app is the
    default), OpenStreetMap, OsmAnd, Organic Maps. No Google."""
    ll = f"{p.lat:.6f},{p.lon:.6f}"
    label = _q(p.name or "luogo")
    return {"geo": f"geo:{ll}?q={ll}({label})",
            "osm": f"https://www.openstreetmap.org/{p.osm_type}/{p.osm_id}",
            "osmand": f"https://osmand.net/map?pin={ll}#17/{p.lat:.5f}/{p.lon:.5f}",
            "organic": f"om://map?ll={ll}&n={label}"}
