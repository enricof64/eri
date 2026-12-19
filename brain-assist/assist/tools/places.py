# SPDX-License-Identifier: MPL-2.0
"""`nearby_places`: «una farmacia aperta qui vicino», «pizzerie vicino a me»
(SPEC §40.3).

Places come from OpenStreetMap (Overpass), around the caller's position
(`here.here()`: the phone live, else the last Dawarich point, else home) or
around a named place (`near`, Nominatim). Sorted by distance, with «open
now / closes at» from the `opening_hours` tag (assist/opening_hours.py), the
address, and links for the person's maps app (geo:, OpenStreetMap, OsmAnd,
Organic Maps). Travel times come from OSRM when `OSRM_URL` is set, else
from the local Valhalla (`VALHALLA_URL`, SPEC §160), else an estimate said as
such; `mappa=true` adds the results as pins on a map artifact. Everything that comes from OSM is external content and goes
to the model inside one `wrap_untrusted` block; the header (where the
search was made from, how old that position is) is ours.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List

from .. import here as here_mod
from .. import opening_hours as oh
from .. import osm
from ..config import settings
from ..untrusted import wrap_untrusted
from ..tool_core import HERE_HINT, ServerTool, ToolContext, register, report

DEFAULT_RADIUS = 1000
MAX_RADIUS = 10000
DEFAULT_LIMIT = 5
MAX_LIMIT = 8


def _int(v: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(int(v), hi))
    except (TypeError, ValueError):
        return default


def _dist(m: float) -> str:
    return f"{int(round(m / 10.0) * 10)} m" if m < 1000 else f"{m / 1000:.1f} km".replace(".", ",")


def _cell(s: str, n: int = 60) -> str:
    s = " ".join(str(s or "").replace("|", "/").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _now() -> datetime:
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(time.time(), ZoneInfo(settings().timezone))


def table(places: List[osm.Place], minutes: List[int], mode: str, estimated: bool,
          now: datetime, country: str, with_links: bool = True) -> str:
    hol = oh.public_holiday(country)
    unit = "car" if mode == "drive" else "walking"
    head = ["#", "Name", "Distance", "Open?", "Type", "Address"] + (["Maps"] if with_links else [])
    rows = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for i, (p, mins) in enumerate(zip(places, minutes), 1):
        st = oh.describe(oh.evaluate(p.tags.get("opening_hours", ""), now, hol), now) \
            if p.tags.get("opening_hours") else ""
        if not st:
            st = "hours not listed" if not p.tags.get("opening_hours") else \
                f"hours: {_cell(p.tags['opening_hours'], 40)}"
        dist = f"{_dist(p.distance_m)} (~{mins} min {unit}{', estimated' if estimated else ''})"
        row = [str(i), _cell(p.name or "(unnamed)", 40), dist, st, _cell(p.kind, 30),
               _cell(p.address or "—", 50)]
        if with_links:
            ln = osm.links(p)
            row.append(f"[map]({ln['geo']}) · [OSM]({ln['osm']}) · [OsmAnd]({ln['osmand']}) · "
                       f"[Organic Maps]({ln['organic']})")
        rows.append("| " + " | ".join(row) + " |")
    return "\n".join(rows)


async def _places_map(ctx: ToolContext, top: List[osm.Place], what: str) -> str:
    """The results as numbered pins on a map artifact (local tiles when
    `MAP_TILES_URL` is set, SPEC §160). Only the places go in: never the
    caller's position (SPEC §40.5). "" = no conversation to store it in."""
    from .valhalla import _map
    content = {"kind": "places", "title": f"{what}: risultati vicini",
               "summary": f"{len(top)} risultati, dal più vicino",
               "stops": [{"n": i, "name": (p.name or p.kind or "luogo")[:60],
                          "lat": round(p.lat, 5), "lon": round(p.lon, 5)}
                         for i, p in enumerate(top, 1)],
               "line": [], "polygon": []}
    return (await _map(ctx, content)).strip()


async def _nearby(ctx: ToolContext, args: Dict[str, Any]) -> str:
    cat, cuisine = osm.resolve_category(args.get("category") or "", args.get("cuisine") or "")
    if not cat:
        report(results=0)
        return ("Category not recognized. Use one of: " + ", ".join(sorted(osm.CATEGORIES)) + ".")
    radius = _int(args.get("radius_m"), DEFAULT_RADIUS, 100, MAX_RADIUS)
    limit = _int(args.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT)
    mode = "drive" if str(args.get("mode") or "").lower() in ("drive", "car", "auto") else "walk"
    open_now = bool(args.get("open_now"))
    near = " ".join(str(args.get("near") or "").split())
    turn_cache = ctx.here.setdefault("osm", {})

    # SPEC §133 (neutral tools in work spaces): no default to the person's
    # current position in a work turn — that is personal data.
    if ((not near or near.lower() in ("qui", "qua", "me", "io", "vicino a me", "here"))
            and getattr(ctx.principal, "space", None) is not None):
        report(results=0)
        return ("In a work space nearby_places needs an explicit place (near): the user's current "
                "position is personal data, not available here. Ask around which place.")

    country = ""
    if near and near.lower() not in ("qui", "qua", "me", "io", "vicino a me", "here"):
        g = await osm.search(near)
        if g is None:
            report(results=0)
            return f"Location «{near}» not found on OpenStreetMap: ask for a more precise address."
        lat, lon, origin = g["lat"], g["lon"], f"Search around: {g['label']} (indicated place)."
        country = g.get("country_code") or ""
    else:
        h = await here_mod.here(ctx)          # may raise WaitingForPhone: the orchestrator asks the phone
        if h is None:
            report(results=0)
            return ("I don't know where the user is (no position from phone, no recent GPS, "
                    "home not configured): ask them where they are or a reference place.")
        lat, lon = h.lat, h.lon
        origin = "Search around user's position. " + here_mod.describe(h)
        rev = await osm.reverse(lat, lon, turn_cache)
        if rev:
            country = rev.get("country_code") or ""
            if rev.get("label"):
                origin += f" Area: {rev['label']}."
    report(source="overpass")
    try:
        data = await osm.overpass(osm.overpass_query(cat, lat, lon, radius, cuisine, args.get("name") or ""))
    except osm.OsmError as e:
        report(err=e.code)
        return f"OpenStreetMap (Overpass) unavailable: {e.message}."
    places = osm.parse_overpass(data, lat, lon)
    now = _now()
    if open_now:
        hol = oh.public_holiday(country)
        status = {id(p): (oh.evaluate(p.tags["opening_hours"], now, hol)
                          if p.tags.get("opening_hours") else None) for p in places}
        # open ones first, then unknown hours (said as such), each by distance; closed out
        places = sorted((p for p in places if status[id(p)] is None or status[id(p)].open),
                        key=lambda p: (status[id(p)] is None, p.distance_m))
    named = [p for p in places if p.name] or places
    top = named[:limit]
    report(results=len(top))
    what = cat + (f" ({cuisine})" if cuisine else "")
    if not top:
        return (f"{origin}\nNo OpenStreetMap results for {what} within {_dist(radius)}"
                + (" open now" if open_now else "") + ". Try a larger radius.")
    mins = await osm.osrm_minutes(lat, lon, top, mode)
    if mins is None:                       # SPEC §160: the local Valhalla, when configured
        from .valhalla import matrix_minutes
        mins = await matrix_minutes(lat, lon, top, mode)
    estimated = mins is None
    if mins is None:
        mins = [osm.estimate_minutes(p.distance_m, mode) for p in top]
    body = table(top, mins, mode, estimated, now, country)
    notes = []
    if estimated:
        notes.append("Times estimated from straight-line distance, not a route.")
    if country and not oh.holidays_known(country):
        notes.append("Holidays in this country unknown: «PH» in hours not evaluated.")
    if args.get("mappa"):
        notes.append(await _places_map(ctx, top, what))
    tail = ("\nTo go there («portami lì»): the phone's navigate tool with destination = name "
            "and address and the place's lat/lon (they are in the geo: link), or the map link.")
    return (f"{origin}\n{len(top)} results for {what} within {_dist(radius)}, closest first "
            f"(OpenStreetMap data, may be incomplete):\n"
            + wrap_untrusted("openstreetmap", body)
            + ("\n" + " ".join(n for n in notes if n) if any(notes) else "") + tail)


register(ServerTool(
    "nearby_places",
    "Nearby places from OpenStreetMap (restaurants, bars, pharmacies, supermarkets, gas stations, ATMs, hospitals, parking, EV charging, bakeries...) around the user's CURRENT position (from phone automatically) or a named place (near). Returns closest with distance, open now/hours, address and map links; mappa=true shows them on a map. Use it for «qui vicino», «vicino a me», «dove posso mangiare», «farmacia aperta».",
    {"type": "object", "properties": {
        "category": {"type": "string", "description":
                     "restaurant, fast_food, cafe, bar, pub, ice_cream, bakery, pharmacy, supermarket, "
                     "fuel, ev_charging, atm, bank, hospital, doctor, dentist, veterinary, parking, "
                     "post_office, toilets, drinking_water, hotel, museum, park, tobacco, train_station, "
                     "bus_stop (also in Italian: farmacia, pizzeria, benzinaio...)"},
        "cuisine": {"type": "string", "description": "restaurants only: pizza, sushi, italian, chinese..."},
        "name": {"type": "string", "description": "part of name (e.g. a chain)"},
        "near": {"type": "string", "description": "a place different from where user is; empty = here"},
        "radius_m": {"type": "integer", "description": "radius in meters, default 1000, max 10000"},
        "open_now": {"type": "boolean", "description": "only those open now (or with unknown hours)"},
        "mappa": {"type": "boolean", "description": "also show the results as numbered pins on a map"},
        "mode": {"type": "string", "enum": ["walk", "drive"], "description": "times walking or driving"},
        "limit": {"type": "integer", "description": "how many, default 5, max 8"}},
     "required": ["category"]},
    _nearby, timeout_s=30, source="overpass",
    ability="nearby places", hint=HERE_HINT, idempotency="natural"))
