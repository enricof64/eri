"""Offline routing from a local Valhalla server (route, optimized_route, isochrone);
optional add-on."""
from __future__ import annotations

import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .. import http, osm
from ..config import settings
from . import REGISTRY, ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.valhalla")

# ── Constants ────────────────────────────────────────────────────────────────

MEZZI = {
    "auto": "auto",
    "macchina": "auto",
    "car": "auto",
    "bici": "bicycle",
    "bicicletta": "bicycle",
    "bicycle": "bicycle",
    "piedi": "pedestrian",
    "a piedi": "pedestrian",
    "pedestrian": "pedestrian",
    "moto": "motorcycle",
    "motorcycle": "motorcycle",
}

MEZZO_IT = {
    "auto": "auto",
    "bicycle": "bici",
    "pedestrian": "a piedi",
    "motorcycle": "moto",
}

# "Percorso in auto", "a piedi" (no "in")
MEZZO_FRASE = {"auto": "in auto", "bicycle": "in bici", "pedestrian": "a piedi", "motorcycle": "in moto"}

MAX_TAPPE = 20
MAX_MINUTI = 120
LINE_POINTS = 1500
POLY_POINTS = 800

ROUTE_TIMEOUT = 15
OPTIMIZED_TIMEOUT = 15
ISOCHRONE_TIMEOUT = 20


# ── Helper functions ─────────────────────────────────────────────────────────

def costing(mezzo: Optional[str]) -> Optional[str]:
    """Map a vehicle type to Valhalla costing mode."""
    if not mezzo:
        return "auto"
    m = (mezzo or "").strip().lower()
    return MEZZI.get(m)


def parse_latlon(s: str) -> Optional[Tuple[float, float]]:
    """Parse 'lat,lon' or 'lat;lon' or 'lat lon' string into (lat, lon) tuple."""
    match = re.match(
        r"^\s*(-?\d{1,3}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$",
        (s or "").strip()
    )
    if not match:
        return None
    try:
        lat = float(match.group(1))
        lon = float(match.group(2))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return (lat, lon)
    except ValueError:
        pass
    return None


def decode_polyline6(s: str) -> List[List[float]]:
    """Decode a Google polyline (precision 1e6) into [[lon, lat], ...]."""
    lat = lon = 0
    points = []
    i = 0
    while i < len(s):
        v = 0
        shift = 0
        while True:
            c = ord(s[i]) - 63
            i += 1
            v |= (c & 0x1f) << shift
            shift += 5
            if not (c & 0x20):
                break
        dlat = ~v >> 1 if (v & 1) else v >> 1
        lat += dlat
        v = 0
        shift = 0
        while True:
            c = ord(s[i]) - 63
            i += 1
            v |= (c & 0x1f) << shift
            shift += 5
            if not (c & 0x20):
                break
        dlon = ~v >> 1 if (v & 1) else v >> 1
        lon += dlon
        points.append([lon / 1e6, lat / 1e6])
    return points


def thin(points: List[Any], n: int) -> List[Any]:
    """Reduce points to at most n, always keeping the last point."""
    if len(points) <= n:
        return points
    k = math.ceil(len(points) / (n - 1))
    result = points[::k]
    if result[-1] is not points[-1]:
        result.append(points[-1])
    return result


def fmt_km(km: float) -> str:
    """Format kilometers: 'N km' or 'N,N km' (Italian decimal)."""
    s = f"{km:.1f}" if km < 10 else f"{km:.0f}"
    return s.replace(".", ",") + " km"


def fmt_time(seconds: int) -> str:
    """Format seconds into 'N min' or 'H h M min'."""
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    mins = minutes % 60
    if mins == 0:
        return f"{hours} h"
    return f"{hours} h {mins} min"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance in km."""
    R = 6371.0
    lat1_r = math.radians(lat1)
    lon1_r = math.radians(lon1)
    lat2_r = math.radians(lat2)
    lon2_r = math.radians(lon2)
    dlat = lat2_r - lat1_r
    dlon = lon2_r - lon1_r
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1_r) * math.cos(lat2_r) * math.sin(dlon / 2) ** 2
    c = 2 * math.asin(math.sqrt(a))
    return R * c


def route_payload(
    points: List[Dict[str, Any]], costing_: str
) -> Dict[str, Any]:
    """Build a Valhalla route request payload."""
    return {
        "locations": [
            {"lat": p["lat"], "lon": p["lon"], "type": "break"}
            for p in points
        ],
        "costing": costing_,
        "units": "km",
        "directions_type": "none",
    }


def iso_payload(
    lat: float, lon: float, costing_: str, minuti: int
) -> Dict[str, Any]:
    """Build a Valhalla isochrone request payload."""
    return {
        "locations": [{"lat": lat, "lon": lon}],
        "costing": costing_,
        "contours": [{"time": minuti}],
        "polygons": True,
    }


def parse_trip(data: Dict[str, Any]) -> Dict[str, Any]:
    """Parse a Valhalla trip response into summary data."""
    trip = data.get("trip")
    if not trip:
        raise ValueError("No trip in response")

    summary = trip.get("summary", {})
    km = summary.get("length", 0)
    seconds = summary.get("time", 0)

    legs = []
    for leg in trip.get("legs", []):
        leg_summary = leg.get("summary", {})
        legs.append({
            "km": leg_summary.get("length", 0),
            "seconds": leg_summary.get("time", 0),
        })

    locations = trip.get("locations", [])
    order = [loc.get("original_index", i) for i, loc in enumerate(locations)]

    line = []
    for leg in trip.get("legs", []):
        shape = leg.get("shape", "")
        if shape:
            line.extend(decode_polyline6(shape))

    return {
        "km": km,
        "seconds": seconds,
        "legs": legs,
        "order": order,
        "line": line,
    }


def outer_ring(geojson: Dict[str, Any]) -> List[List[float]]:
    """Extract the outer ring from a GeoJSON feature."""
    features = geojson.get("features", [])
    if not features:
        return []

    geometry = features[0].get("geometry", {})
    geom_type = geometry.get("type", "")
    coordinates = geometry.get("coordinates", [])

    if geom_type == "Polygon" and coordinates:
        return coordinates[0]
    elif geom_type == "MultiPolygon" and coordinates:
        # Return the ring with the most points
        max_ring = []
        for poly in coordinates:
            if poly and len(poly[0]) > len(max_ring):
                max_ring = poly[0]
        return max_ring

    return []


# ── Network ──────────────────────────────────────────────────────────────────

class ValhallaError(Exception):
    """Valhalla-specific error."""
    pass


def _unreachable(e: Exception) -> str:
    return f"Valhalla non raggiungibile ({type(e).__name__}): rispondi senza calcolare il percorso o stima a voce."


async def _post(path: str, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    """POST to Valhalla and return JSON response."""
    base = settings().valhalla_url
    if not base:
        raise ValhallaError("Valhalla non configurato")

    try:
        r = await http.client().post(
            f"{base}{path}",
            json=payload,
            timeout=timeout,
        )
        if r.status_code == 400:
            try:
                data = r.json()
                error_msg = data.get("error", "Errore sconosciuto")
                if isinstance(error_msg, str) and len(error_msg) > 160:
                    error_msg = error_msg[:160]
                raise ValhallaError(error_msg)
            except (ValueError, KeyError):
                raise ValhallaError("HTTP 400")
        r.raise_for_status()
        data = r.json()
    except ValueError:
        raise ValhallaError("risposta non valida")
    except httpx.HTTPStatusError as e:
        if e.response.status_code >= 400:
            raise ValhallaError(f"HTTP {e.response.status_code}")
        raise
    if not isinstance(data, dict):
        raise ValhallaError("risposta non valida")
    return data


async def _resolve(tappa: str) -> Optional[Dict[str, Any]]:
    """Resolve a place name to {name, lat, lon}, trying lat,lon first."""
    coords = parse_latlon(tappa)
    if coords:
        lat, lon = coords
        return {"name": tappa.strip(), "lat": lat, "lon": lon}

    hit = await osm.search(tappa)
    if hit:
        return {
            "name": tappa.strip()[:60],
            "lat": hit["lat"],
            "lon": hit["lon"],
        }

    return None


async def _map(
    ctx: ToolContext, content: Dict[str, Any]
) -> str:
    """Store a map artifact and return a space + link, or empty string."""
    if not ctx.conversation or not ctx.conversation.get("id"):
        return ""

    try:
        from ..artifacts.tool import _store_new

        cid = ctx.conversation["id"]
        owner = ctx.conversation.get("owner", ctx.principal.user_id)
        title = content.get("title", "Mappa")

        link = await _store_new(
            ctx,
            cid,
            owner,
            "map",
            title,
            json.dumps(content, ensure_ascii=False),
            None,
        )
        return " " + link if link else ""
    except Exception as e:  # noqa: BLE001 — a map failure never fails the route
        log.warning("map artifact not stored: %s", type(e).__name__)
        return ""


# ── Tools ────────────────────────────────────────────────────────────────────

async def _percorso(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """Calculate a route between stops."""
    # Parse tappe
    tappe_raw = args.get("tappe", [])
    if isinstance(tappe_raw, str):
        # Split on semicolon, arrow, or newline
        tappe_raw = re.split(r"[;\n]|->|→", tappe_raw)

    tappe = [t.strip() for t in tappe_raw if isinstance(t, str) and t.strip()]

    if len(tappe) < 2:
        return "Servono almeno due tappe (nomi di luoghi o \"lat,lon\")."
    if len(tappe) > MAX_TAPPE:
        return f"Massimo {MAX_TAPPE} tappe."

    mezzo_str = (args.get("mezzo") or "auto").strip().lower()
    costing_mode = costing(mezzo_str)
    if costing_mode is None:
        return "Mezzo sconosciuto: usa auto, bici, a piedi o moto."

    base = settings().valhalla_url
    if not base:
        report(err="valhalla_disabled")
        return "Valhalla non è configurato."

    # Resolve stops
    stops = []
    unresolved = []
    for tappa in tappe:
        resolved = await _resolve(tappa)
        if resolved:
            stops.append(resolved)
        else:
            unresolved.append(tappa)

    if unresolved:
        report(err="geocode")
        return f"Non trovo: {', '.join(unresolved)}. Dammi un nome più preciso o le coordinate \"lat,lon\"."

    # Choose route vs optimized_route
    ordina = bool(args.get("ordina"))
    if ordina and len(stops) >= 4:
        path = "/optimized_route"
        timeout = OPTIMIZED_TIMEOUT
    else:
        path = "/route"
        timeout = ROUTE_TIMEOUT

    # Build and send payload
    payload = route_payload(stops, costing_mode)

    try:
        data = await _post(path, payload, timeout)
    except httpx.HTTPError as e:
        report(err=type(e).__name__)
        return _unreachable(e)
    except ValhallaError as e:
        msg = str(e)
        if "No suitable edges" in msg:
            msg = "Una tappa è lontana da ogni strada (o fuori dalla mappa caricata)."
        report(err="valhalla")
        return f"Valhalla: {msg}"

    # Parse trip
    try:
        trip_data = parse_trip(data)
    except (ValueError, KeyError):
        report(err="parse_error")
        return "Errore nel parsing della risposta Valhalla."

    # Reorder stops by original_index
    ordered_stops = [None] * len(stops)
    for i, orig_idx in enumerate(trip_data["order"]):
        if 0 <= orig_idx < len(stops) and i < len(stops):
            ordered_stops[i] = stops[orig_idx]
    if any(s is None for s in ordered_stops):
        ordered_stops = stops

    # Format output
    lines = []
    mezzo_it = MEZZO_IT.get(costing_mode, mezzo_str)

    if ordina and len(stops) >= 4:
        visiting_order = " → ".join([s["name"] for s in ordered_stops])
        lines.append(f"Ordine migliore (partenza e arrivo fissi): {visiting_order}.")

    total_km = trip_data["km"]
    total_seconds = trip_data["seconds"]
    num_legs = len(trip_data["legs"])

    lines.append(
        f"Percorso {MEZZO_FRASE.get(costing_mode, mezzo_it)}: {fmt_km(total_km)}, "
        f"{fmt_time(total_seconds)} ({num_legs} {'tratta' if num_legs == 1 else 'tratte'})."
    )

    for i, leg in enumerate(trip_data["legs"]):
        leg_km = leg["km"]
        leg_seconds = leg["seconds"]
        # Find names of this leg's endpoints
        if i < len(ordered_stops) and i + 1 < len(ordered_stops):
            from_name = ordered_stops[i]["name"]
            to_name = ordered_stops[i + 1]["name"]
            lines.append(
                f"{i + 1}. {from_name} → {to_name}: {fmt_km(leg_km)}, {fmt_time(leg_seconds)}"
            )

    lines.append("Tempi stimati senza traffico.")

    # Optionally add map
    if args.get("mappa"):
        content = {
            "kind": "route",
            "title": f"{ordered_stops[0]['name']} → {ordered_stops[-1]['name']}"
            if len(ordered_stops) <= 3
            else " → ".join([s["name"] for s in ordered_stops[:3]]) + "…",
            "summary": f"{fmt_km(total_km)} · {fmt_time(total_seconds)} · {mezzo_it}",
            "stops": [
                {
                    "n": i + 1,
                    "name": s["name"],
                    "lat": round(s["lat"], 5),
                    "lon": round(s["lon"], 5),
                }
                for i, s in enumerate(ordered_stops)
            ],
            "line": [[round(pt[0], 5), round(pt[1], 5)] for pt in thin(trip_data["line"], LINE_POINTS)],
            "polygon": [],
        }
        m = await _map(ctx, content)
        if m:
            lines.append(m.strip())

    report(source="valhalla", results=len(trip_data["legs"]))
    return "\n".join(lines)


async def _isocrona(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """Calculate an isochrone (reachable area in N minutes)."""
    luogo = (args.get("luogo") or "").strip()
    if not luogo:
        return "Serve il luogo di partenza."

    try:
        asked = int(args.get("minuti") or 30)
    except (TypeError, ValueError):
        asked = 30
    minuti = max(5, min(asked, MAX_MINUTI))
    minuti_msg = ""
    if asked != minuti:
        minuti_msg = f" (limitato a {minuti} min)"

    mezzo_str = (args.get("mezzo") or "auto").strip().lower()
    costing_mode = costing(mezzo_str)
    if costing_mode is None:
        return "Mezzo sconosciuto: usa auto, bici, a piedi o moto."

    base = settings().valhalla_url
    if not base:
        report(err="valhalla_disabled")
        return "Valhalla non è configurato."

    # Resolve the place
    start = await _resolve(luogo)
    if not start:
        report(err="geocode")
        return f"Non trovo il luogo '{luogo}'. Dammi un nome più preciso o le coordinate \"lat,lon\"."

    # Send isochrone request
    payload = iso_payload(start["lat"], start["lon"], costing_mode, minuti)

    try:
        data = await _post("/isochrone", payload, ISOCHRONE_TIMEOUT)
    except httpx.HTTPError as e:
        report(err=type(e).__name__)
        return _unreachable(e)
    except ValhallaError as e:
        msg = str(e)
        report(err="valhalla")
        return f"Valhalla: {msg}"

    # Extract the polygon
    ring = outer_ring(data)
    if not ring:
        return "Nessuna area raggiungibile calcolata."

    # Calculate distances and area
    center_lat = start["lat"]
    center_lon = start["lon"]

    max_dist = 0.0
    quad_dists = {"N": 0.0, "E": 0.0, "S": 0.0, "O": 0.0}

    for pt in ring:
        lon, lat = pt[0], pt[1]
        dist = haversine_km(center_lat, center_lon, lat, lon)
        max_dist = max(max_dist, dist)

        # Bearing from center
        dy = lat - center_lat
        dx = (lon - center_lon) * math.cos(math.radians(center_lat))
        bearing = math.degrees(math.atan2(dx, dy)) % 360

        # Assign to quadrant
        if 315 <= bearing or bearing < 45:
            key = "N"
        elif 45 <= bearing < 135:
            key = "E"
        elif 135 <= bearing < 225:
            key = "S"
        else:
            key = "O"

        quad_dists[key] = max(quad_dists[key], dist)

    # Compute area using shoelace formula with equirectangular projection
    area_km2 = 0.0
    if len(ring) > 2:
        x_scale = 111.32 * math.cos(math.radians(center_lat))
        y_scale = 110.57
        x_prev = (ring[-1][0] - center_lon) * x_scale
        y_prev = (ring[-1][1] - center_lat) * y_scale
        for lon, lat in ring:
            x = (lon - center_lon) * x_scale
            y = (lat - center_lat) * y_scale
            area_km2 += x * y_prev - x_prev * y
            x_prev = x
            y_prev = y
        area_km2 = abs(area_km2) / 2

    mezzo_it = MEZZO_IT.get(costing_mode, mezzo_str)
    area_fmt = f"{int(round(area_km2)):,}".replace(",", ".")

    summary = (
        f"In {minuti} min {MEZZO_FRASE.get(costing_mode, mezzo_it)} da {start['name']} arrivi fino a circa "
        f"{int(round(max_dist))} km in linea d'aria "
        f"(nord {int(round(quad_dists['N']))} km, est {int(round(quad_dists['E']))} km, "
        f"sud {int(round(quad_dists['S']))} km, ovest {int(round(quad_dists['O']))} km); "
        f"area ≈ {area_fmt} km². Per sapere se un posto preciso è dentro, usa percorso."
    )
    if minuti_msg:
        summary = summary.replace(f"In {minuti} min", f"In {minuti} min{minuti_msg}")

    # Optionally add map
    if args.get("mappa"):
        content = {
            "kind": "isochrone",
            "title": f"{start['name']}: {minuti} min {mezzo_it}",
            "summary": f"{minuti} min · {mezzo_it}",
            "stops": [
                {
                    "n": 1,
                    "name": start["name"],
                    "lat": round(start["lat"], 5),
                    "lon": round(start["lon"], 5),
                }
            ],
            "line": [],
            "polygon": [[round(pt[0], 5), round(pt[1], 5)] for pt in thin(ring, POLY_POINTS)],
        }
        summary += await _map(ctx, content)

    report(source="valhalla", results=1)
    return summary


# ── Registration ─────────────────────────────────────────────────────────────

PERCORSO = ServerTool(
    "percorso",
    "Calcola un percorso stradale offline (Italia e Francia) fra due o più tappe: km e tempo totali e per tratta. "
    "Usalo per viaggi, gite, distanze stradali, tempi di guida/bici/a piedi, «quanto ci metto da A a B», "
    "e con ordina=true per trovare l'ordine migliore delle tappe intermedie (prima e ultima restano fisse). "
    "Per un road trip o un giro con 4 o più tappe usa ordina=true, a meno che l'utente chieda esplicitamente quell'ordine; "
    "nella risposta di' se l'ordine è cambiato e quanti km si risparmiano. "
    "Con mappa=true mostra all'utente una mappa con le tappe numerate e la linea del percorso: usala quando chiede la mappa o pianifica un road trip.",
    {
        "type": "object",
        "properties": {
            "tappe": {
                "type": "array",
                "items": {"type": "string"},
                "description": "nomi di luoghi o \"lat,lon\", in ordine",
            },
            "mezzo": {
                "type": "string",
                "enum": ["auto", "bici", "a piedi", "moto"],
                "description": "mezzo di trasporto",
            },
            "ordina": {
                "type": "boolean",
                "description": "trova l'ordine migliore delle tappe intermedie",
            },
            "mappa": {
                "type": "boolean",
                "description": "mostra la mappa con le tappe e il percorso",
            },
        },
        "required": ["tappe"],
    },
    _percorso,
    source="valhalla",
    feature="valhalla",
    # geocoding is 1 request/s (Nominatim policy) for names not yet cached
    timeout_s=60,
)

ISOCRONA = ServerTool(
    "isocrona",
    "Calcola offline fin dove si arriva da un luogo in N minuti (auto, bici, a piedi, moto; massimo 120): "
    "«dove posso arrivare in 2 ore», «cosa raggiungo in mezz'ora a piedi». "
    "Restituisce la distanza massima per direzione e l'area; con mappa=true mostra la zona su una mappa.",
    {
        "type": "object",
        "properties": {
            "luogo": {
                "type": "string",
                "description": "nome del luogo o \"lat,lon\"",
            },
            "minuti": {
                "type": "integer",
                "description": "minuti massimi, 5-120 (default 30)",
            },
            "mezzo": {
                "type": "string",
                "enum": ["auto", "bici", "a piedi", "moto"],
                "description": "mezzo di trasporto",
            },
            "mappa": {
                "type": "boolean",
                "description": "mostra la zona su una mappa",
            },
        },
        "required": ["luogo", "minuti"],
    },
    _isocrona,
    source="valhalla",
    feature="valhalla",
    timeout_s=30,
)


def install() -> bool:
    """Optional add-on: register the tools only when `VALHALLA_URL` is set."""
    on = bool((os.getenv("VALHALLA_URL") or "").strip())
    for t in (PERCORSO, ISOCRONA):
        if on:
            register(t)
        else:
            REGISTRY.pop(t.name, None)
    return on


install()
