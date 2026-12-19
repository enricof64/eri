# SPDX-License-Identifier: MPL-2.0
"""Offline routing from a local Valhalla server (route, optimized_route, isochrone,
the travel-time matrix for `nearby_places`); optional add-on.

A stop can be the person's own position (SPEC §160): «casa» is the configured
home, «qui» the position `here()` finds (phone, then Dawarich, then home).
Those stops are named, never printed as coordinates, and a measured position
(phone, Dawarich) is never written into a stored map (SPEC §40.5)."""
from __future__ import annotations

import json
import logging
import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .. import here as here_mod
from .. import http, osm
from ..config import settings
from ..tool_core import REGISTRY, ServerTool, ToolContext, register, report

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
MATRIX_TIMEOUT = 4
NO_MAP_MEASURED = ("(Mappa non salvata: il percorso parte dalla posizione misurata della persona, "
                   "che non viene memorizzata; per una mappa usa un luogo con nome.)")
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


HOME_WORDS = frozenset({"casa", "a casa", "da casa", "casa mia", "home", "maison"})
HERE_WORDS = frozenset({"qui", "qua", "here", "me", "io", "dove sono", "da qui", "da qua",
                        "la mia posizione", "mia posizione", "posizione attuale", "vicino a me"})


class StopError(Exception):
    """A personal stop that cannot be used: the message is for the model."""


async def matrix_minutes(lat: float, lon: float, places: List[Any], mode: str) -> Optional[List[int]]:
    """Travel minutes from one point to each place (`nearby_places`), from
    Valhalla's sources_to_targets; None = not configured or failed (the
    caller then estimates). `places` have .lat/.lon; `mode` walk|drive."""
    base = settings().valhalla_url
    if not base or not places:
        return None
    payload = {"sources": [{"lat": round(lat, 5), "lon": round(lon, 5)}],
               "targets": [{"lat": round(p.lat, 5), "lon": round(p.lon, 5)} for p in places],
               "costing": "auto" if mode == "drive" else "pedestrian"}
    try:
        data = await _post("/sources_to_targets", payload, MATRIX_TIMEOUT)
        row = (data.get("sources_to_targets") or [[]])[0]
        if len(row) != len(places):
            return None
        out: List[int] = [0] * len(places)
        for cell in row:
            t = cell.get("time")
            if t is None:            # a place off the road graph: no honest number
                return None
            out[int(cell["to_index"])] = max(1, round(float(t) / 60))
        return out
    except (httpx.HTTPError, ValhallaError, KeyError, IndexError, TypeError, ValueError):
        log.warning("valhalla matrix failed")
        return None


async def _resolve_personal(ctx: Optional[ToolContext], tappa: str) -> Optional[Dict[str, Any]]:
    """«casa» / «qui» -> {name, lat, lon, measured}; None = not a personal word.
    May raise here.WaitingForPhone (the orchestrator asks the phone and runs
    the tool again) or StopError."""
    w = " ".join((tappa or "").lower().split())
    home = w in HOME_WORDS
    if not home and w not in HERE_WORDS:
        return None
    if ctx is None:
        raise StopError(f"«{tappa}»: posizione non disponibile qui, serve un luogo preciso.")
    # SPEC §133: in a work space the person's position is personal data
    if getattr(ctx.principal, "space", None) is not None:
        raise StopError(f"«{tappa}»: in uno spazio di lavoro la posizione personale non è "
                        "disponibile; chiedi un luogo preciso.")
    h = await here_mod.here(ctx, prefer_home=home)
    if h is None:
        raise StopError("Casa non configurata: chiedi da dove si parte." if home else
                        "Non so dove si trova la persona: chiedile da dove parte.")
    if h.source == "home":
        name = "Casa"
    else:
        name = "Posizione attuale" if h.live else (f"Ultima posizione ({h.label})" if h.label
                                                   else "Ultima posizione nota")
    return {"name": name, "lat": h.lat, "lon": h.lon, "measured": h.source != "home"}


async def _resolve(tappa: str, ctx: Optional[ToolContext] = None) -> Optional[Dict[str, Any]]:
    """Resolve a stop to {name, lat, lon}: «casa»/«qui», then lat,lon, then a name."""
    personal = await _resolve_personal(ctx, tappa)
    if personal:
        return personal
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
        try:
            resolved = await _resolve(tappa, ctx)
        except StopError as e:
            report(err="personal_stop")
            return str(e)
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

    # Optionally add map (never with a measured position in it: SPEC §40.5)
    if args.get("mappa") and any(st.get("measured") for st in ordered_stops):
        lines.append(NO_MAP_MEASURED)
    elif args.get("mappa"):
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
    try:
        start = await _resolve(luogo, ctx)
    except StopError as e:
        report(err="personal_stop")
        return str(e)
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

    # Optionally add map (never with a measured position in it: SPEC §40.5)
    if args.get("mappa") and start.get("measured"):
        summary += " " + NO_MAP_MEASURED
    elif args.get("mappa"):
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
    "Calculate an offline road route (Italy and France) between two or more stops: total and per-segment km and time. "
    "Use for trips, drives, road distances, drive/bike/walk times, «quanto ci metto da A a B», "
    "and with ordina=true to find best order for intermediate stops (first and last fixed). "
    "For a road trip or tour with 4+ stops use ordina=true unless user explicitly asks for that order; "
    "in response say if order changed and how many km saved. "
    "With mappa=true show user a map with numbered stops and route line: use when they ask for map or planning a road trip.",
    {
        "type": "object",
        "properties": {
            "tappe": {
                "type": "array",
                "items": {"type": "string"},
                "description": "place names or \"lat,lon\", in order; "
                               "\"casa\" = the user's home, \"qui\" = where the user is now",
            },
            "mezzo": {
                "type": "string",
                "enum": ["auto", "bici", "a piedi", "moto"],
                "description": "vehicle type",
            },
            "ordina": {
                "type": "boolean",
                "description": "find best order for intermediate stops",
            },
            "mappa": {
                "type": "boolean",
                "description": "show map with stops and route",
            },
        },
        "required": ["tappe"],
    },
    _percorso,
    source="valhalla",
    feature="valhalla",
    # geocoding is 1 request/s (Nominatim policy) for names not yet cached
    timeout_s=60,
    ability="routes and travel times (offline)",
    idempotency="natural")

ISOCRONA = ServerTool(
    "isocrona",
    "Calculate offline how far you can go from a place in N minutes (car, bike, walk, motorcycle; max 120): "
    "«dove posso arrivare in 2 ore», «cosa raggiungo in mezz'ora a piedi». "
    "Returns max distance per direction and area; with mappa=true show zone on a map.",
    {
        "type": "object",
        "properties": {
            "luogo": {
                "type": "string",
                "description": "place name or \"lat,lon\"; \"casa\" = home, \"qui\" = where the user is",
            },
            "minuti": {
                "type": "integer",
                "description": "max minutes, 5-120 (default 30)",
            },
            "mezzo": {
                "type": "string",
                "enum": ["auto", "bici", "a piedi", "moto"],
                "description": "vehicle type",
            },
            "mappa": {
                "type": "boolean",
                "description": "show zone on a map",
            },
        },
        "required": ["luogo", "minuti"],
    },
    _isocrona,
    source="valhalla",
    feature="valhalla",
    timeout_s=30,
    ability="areas reachable within a given time",
    idempotency="natural")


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
