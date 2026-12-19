# SPDX-License-Identifier: MPL-2.0
"""weather: forecasts from Open-Meteo (free, no key).

It is not in the SPEC's P0 list but it answers in ~0.3 s a very
frequent question, which with web_search would cost 2-3 model rounds (the
snippets of weather sites do not contain temperatures: read_url is needed)."""
from __future__ import annotations

import os
from typing import Any, Dict

from .. import here as here_mod
from .. import http, osm
from ..lang import default_lang
from ..config import settings
from ..tool_core import HERE_HINT, ServerTool, ToolContext, register, report
from .. import instance as _inst

WMO = {0: "sereno", 1: "quasi sereno", 2: "parzialmente nuvoloso", 3: "coperto",
       45: "nebbia", 48: "nebbia con brina", 51: "pioviggine debole", 53: "pioviggine",
       55: "pioviggine intensa", 56: "pioviggine gelata", 57: "pioviggine gelata intensa",
       61: "pioggia debole", 63: "pioggia", 65: "pioggia forte", 66: "pioggia gelata",
       67: "pioggia gelata forte", 71: "neve debole", 73: "neve", 75: "neve forte",
       77: "granuli di neve", 80: "rovesci deboli", 81: "rovesci", 82: "rovesci violenti",
       85: "rovesci di neve", 86: "rovesci di neve forti", 95: "temporale",
       96: "temporale con grandine", 99: "temporale con grandine forte"}


_GEO: Dict[str, dict] = {}


async def _geocode(place: str) -> dict:
    """Cities don't move: cache with no expiration (first call to
    Open-Meteo cost 4 s once, measured)."""
    key = place.lower()
    if key in _GEO:
        return _GEO[key]
    g = await http.client().get("https://geocoding-api.open-meteo.com/v1/search", timeout=5,
                                params={"name": place, "count": 1, "language": default_lang()})
    g.raise_for_status()
    res = (g.json().get("results") or [])
    loc = res[0] if res else {}
    if loc and len(_GEO) < 500:
        _GEO[key] = loc
    return loc


def _default_place() -> str:
    """`WEATHER_DEFAULT_LOCATION`, otherwise the home name (WEATHER_HOME_NAME)."""
    return ((os.getenv("WEATHER_DEFAULT_LOCATION") or "").strip()
            or (_inst.getenv("WEATHER_HOME_NAME") or "").strip())


# SPEC §40: «che tempo fa?» without a place = where the person IS (here.py),
# «a casa» = the configured home.
HERE_WORDS = {"", "qui", "qua", "qui vicino", "dove sono", "dove mi trovo", "vicino a me",
              "la mia posizione", "posizione attuale", "mia posizione", "here", "ici"}
HOME_WORDS = {"casa", "a casa", "home", "casa mia", "a casa mia", "maison", "chez moi"}


def _days(args: Dict[str, Any]) -> int:
    try:
        return max(1, min(int(args.get("days") or 3), 7))
    except (TypeError, ValueError):
        return 3


async def _forecast(lat: float, lon: float, tz: str, days: int) -> dict:
    f = await http.client().get("https://api.open-meteo.com/v1/forecast", timeout=5, params={
        "latitude": lat, "longitude": lon,
        "timezone": tz, "forecast_days": days,
        "current": "temperature_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,precipitation_sum,wind_speed_10m_max"})
    f.raise_for_status()
    return f.json()


def _lines(head: str, d: dict) -> str:
    cur = d.get("current") or {}
    out = [f"{head} Now: {cur.get('temperature_2m')}°C, {WMO.get(cur.get('weather_code'), '?')}, "
           f"wind {cur.get('wind_speed_10m')} km/h."]
    dy = d.get("daily") or {}
    report(results=len(dy.get("time") or []))
    for i, day in enumerate(dy.get("time") or []):
        out.append(f"{day}: {WMO.get(dy['weather_code'][i], '?')}, "
                   f"low {dy['temperature_2m_min'][i]}°C high {dy['temperature_2m_max'][i]}°C, "
                   f"rain {dy['precipitation_probability_max'][i]}% "
                   f"({dy['precipitation_sum'][i]} mm), max wind {dy['wind_speed_10m_max'][i]} km/h")
    return "\n".join(out)


async def _by_name(place: str, days: int) -> str:
    loc = await _geocode(place)
    if not loc:
        report(results=0)
        return f"Location '{place}' not found."
    d = await _forecast(loc["latitude"], loc["longitude"], loc.get("timezone") or settings().timezone, days)
    return _lines(f"{loc.get('name')} ({loc.get('country_code', '')}).", d)


async def _weather(ctx: ToolContext, args: Dict[str, Any]) -> str:
    raw = " ".join((args.get("location") or "").split())
    key = raw.lower().strip(" ?.!")
    days = _days(args)
    # SPEC §133 (neutral tools in work spaces): no default to the person's
    # current/home position in a work turn — that is personal data.
    if (key in HOME_WORDS or key in HERE_WORDS) and getattr(ctx, "principal", None) is not None \
            and getattr(ctx.principal, "space", None) is not None:
        report(results=0)
        return ("In a work space weather needs an explicit city: the user's current position and "
                "home are personal data, not available here. Ask which city.")
    if key in HOME_WORDS:
        h = await here_mod.here(ctx, prefer_home=True)
        if h is None:
            place = _default_place()
            if not place:
                report(results=0)
                return "Home not configured: ask the user which city."
            return await _by_name(place, days)
        d = await _forecast(round(h.lat, 2), round(h.lon, 2), "auto", days)
        return _lines(f"Home{(' (' + h.label + ')') if h.label else ''}.", d)
    if key in HERE_WORDS:
        h = await here_mod.here(ctx)        # may raise WaitingForPhone: the orchestrator asks the phone
        if h is None:
            place = _default_place()
            if not place:
                report(results=0)
                return "No location given and position unknown: ask the user which city."
            return await _by_name(place, days)
        if h.source == "home" and (os.getenv("WEATHER_DEFAULT_LOCATION") or "").strip():
            return await _by_name(os.environ["WEATHER_DEFAULT_LOCATION"].strip(), days)
        label = h.label.split(",")[-1].strip() if h.source == "dawarich" and h.label else h.label
        if h.source == "phone":
            # the city only (zoom 10): enough for a forecast, less precise to send
            rev = await osm.reverse(round(h.lat, 2), round(h.lon, 2), ctx.here.setdefault("osm", {}), zoom=10)
            label = (rev or {}).get("city") or (rev or {}).get("label") or ""
        # ~1 km is plenty for a forecast: Open-Meteo never gets the exact position
        d = await _forecast(round(h.lat, 2), round(h.lon, 2), "auto", days)
        return _lines(f"{label or 'Posizione attuale'}. {here_mod.describe(h)}", d)
    return await _by_name(raw, days)


register(ServerTool(
    "weather",
    "Current weather and daily forecast (up to 7 days). Without location: where the user is NOW (phone position, else last GPS, else home; result says which). location='casa' = home.",
    {"type": "object", "properties": {
        "location": {"type": "string", "description": "città (in Italian or local language), "
                                                      "'casa', oppure vuoto = dove si trova l'utente"},
        "days": {"type": "integer", "description": "giorni di previsione, 1-7 (oggi incluso)"}}},
    _weather, source="open-meteo", feature="weather",
    ability="weather", hint=HERE_HINT, idempotency="natural"))
