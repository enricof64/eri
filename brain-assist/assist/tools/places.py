"""`nearby_places`: «una farmacia aperta qui vicino», «pizzerie vicino a me»
(SPEC §40.3).

Places come from OpenStreetMap (Overpass), around the caller's position
(`here.here()`: the phone live, else the last Dawarich point, else home) or
around a named place (`near`, Nominatim). Sorted by distance, with «open
now / closes at» from the `opening_hours` tag (assist/opening_hours.py), the
address, and links for the person's maps app (geo:, OpenStreetMap, OsmAnd,
Organic Maps). Everything that comes from OSM is external content and goes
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
from . import ServerTool, ToolContext, register, report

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
    unit = "auto" if mode == "drive" else "a piedi"
    head = ["#", "Nome", "Distanza", "Aperto?", "Tipo", "Indirizzo"] + (["Mappe"] if with_links else [])
    rows = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for i, (p, mins) in enumerate(zip(places, minutes), 1):
        st = oh.describe(oh.evaluate(p.tags.get("opening_hours", ""), now, hol), now) \
            if p.tags.get("opening_hours") else ""
        if not st:
            st = "orari non indicati" if not p.tags.get("opening_hours") else \
                f"orari: {_cell(p.tags['opening_hours'], 40)}"
        dist = f"{_dist(p.distance_m)} (~{mins} min {unit}{', stima' if estimated else ''})"
        row = [str(i), _cell(p.name or "(senza nome)", 40), dist, st, _cell(p.kind, 30),
               _cell(p.address or "—", 50)]
        if with_links:
            ln = osm.links(p)
            row.append(f"[mappa]({ln['geo']}) · [OSM]({ln['osm']}) · [OsmAnd]({ln['osmand']}) · "
                       f"[Organic Maps]({ln['organic']})")
        rows.append("| " + " | ".join(row) + " |")
    return "\n".join(rows)


async def _nearby(ctx: ToolContext, args: Dict[str, Any]) -> str:
    cat, cuisine = osm.resolve_category(args.get("category") or "", args.get("cuisine") or "")
    if not cat:
        report(results=0)
        return ("Categoria non riconosciuta. Usa una di: " + ", ".join(sorted(osm.CATEGORIES)) + ".")
    radius = _int(args.get("radius_m"), DEFAULT_RADIUS, 100, MAX_RADIUS)
    limit = _int(args.get("limit"), DEFAULT_LIMIT, 1, MAX_LIMIT)
    mode = "drive" if str(args.get("mode") or "").lower() in ("drive", "car", "auto") else "walk"
    open_now = bool(args.get("open_now"))
    near = " ".join(str(args.get("near") or "").split())
    turn_cache = ctx.here.setdefault("osm", {})

    country = ""
    if near and near.lower() not in ("qui", "qua", "me", "io", "vicino a me", "here"):
        g = await osm.search(near)
        if g is None:
            report(results=0)
            return f"Non trovo il luogo «{near}» su OpenStreetMap: chiedi un indirizzo più preciso."
        lat, lon, origin = g["lat"], g["lon"], f"Ricerca intorno a: {g['label']} (luogo indicato)."
        country = g.get("country_code") or ""
    else:
        h = await here_mod.here(ctx)          # may raise WaitingForPhone: the orchestrator asks the phone
        if h is None:
            report(results=0)
            return ("Non so dove si trova l'utente (nessuna posizione dal telefono, nessun GPS "
                    "recente, casa non configurata): chiedigli dove si trova o un luogo di riferimento.")
        lat, lon = h.lat, h.lon
        origin = "Ricerca intorno alla posizione dell'utente. " + here_mod.describe(h)
        rev = await osm.reverse(lat, lon, turn_cache)
        if rev:
            country = rev.get("country_code") or ""
            if rev.get("label"):
                origin += f" Zona: {rev['label']}."
    report(source="overpass")
    try:
        data = await osm.overpass(osm.overpass_query(cat, lat, lon, radius, cuisine, args.get("name") or ""))
    except osm.OsmError as e:
        report(err=e.code)
        return f"OpenStreetMap (Overpass) non disponibile: {e.message}."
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
        return (f"{origin}\nNessun risultato OpenStreetMap per {what} entro {_dist(radius)}"
                + (" aperto adesso" if open_now else "") + ". Prova un raggio più ampio.")
    mins = await osm.osrm_minutes(lat, lon, top, mode)
    estimated = mins is None
    if mins is None:
        mins = [osm.estimate_minutes(p.distance_m, mode) for p in top]
    body = table(top, mins, mode, estimated, now, country)
    notes = []
    if estimated:
        notes.append("Tempi stimati dalla distanza in linea d'aria, non da un percorso.")
    if country and not oh.holidays_known(country):
        notes.append("Festivi di questo paese non noti: «PH» negli orari non è valutato.")
    tail = ("\nPer andarci («portami lì»): lo strumento navigate del telefono con destination = nome "
            "e indirizzo e lat/lon del posto (sono nel link geo:), oppure il link della mappa.")
    return (f"{origin}\n{len(top)} risultati per {what} entro {_dist(radius)}, dal più vicino "
            f"(dati OpenStreetMap, possono essere incompleti):\n"
            + wrap_untrusted("openstreetmap", body)
            + ("\n" + " ".join(notes) if notes else "") + tail)


register(ServerTool(
    "nearby_places",
    "Luoghi vicini da OpenStreetMap (ristoranti, bar, farmacie, supermercati, benzinai, "
    "bancomat, ospedali, parcheggi, colonnine, panetterie...) intorno alla posizione ATTUALE "
    "dell'utente (presa dal telefono in automatico) o a un luogo indicato (near). Restituisce i "
    "più vicini con distanza, aperto adesso/orario, indirizzo e link alla mappa. Usalo per "
    "«qui vicino», «vicino a me», «dove posso mangiare», «farmacia aperta».",
    {"type": "object", "properties": {
        "category": {"type": "string", "description":
                     "restaurant, fast_food, cafe, bar, pub, ice_cream, bakery, pharmacy, supermarket, "
                     "fuel, ev_charging, atm, bank, hospital, doctor, dentist, veterinary, parking, "
                     "post_office, toilets, drinking_water, hotel, museum, park, tobacco, train_station, "
                     "bus_stop (anche in italiano: farmacia, pizzeria, benzinaio...)"},
        "cuisine": {"type": "string", "description": "solo ristoranti: pizza, sushi, italian, chinese..."},
        "name": {"type": "string", "description": "parte del nome (es. una catena)"},
        "near": {"type": "string", "description": "un luogo diverso da dove si trova l'utente; vuoto = qui"},
        "radius_m": {"type": "integer", "description": "raggio in metri, default 1000, max 10000"},
        "open_now": {"type": "boolean", "description": "solo quelli aperti adesso (o con orari ignoti)"},
        "mode": {"type": "string", "enum": ["walk", "drive"], "description": "tempi a piedi o in auto"},
        "limit": {"type": "integer", "description": "quanti, default 5, max 8"}},
     "required": ["category"]},
    _nearby, timeout_s=30, source="overpass"))
