# SPDX-License-Identifier: AGPL-3.0-only
"""«Completa con ERI» for the calendar card (SPEC §362.6): from a place NAME in the confirmation, a postal address and the
public contact details OpenStreetMap has for it, ready to be edited before the person taps «Aggiungi».

Deliberately NOT an agent loop: one read-only OpenStreetMap (Nominatim) lookup, no model, nothing written, nothing
created. Everything that comes back is external text: it is cleaned (control and bidi characters out, clipped, a phone
reduced to phone characters, a web address to http(s)) and it only ever reaches the person's editable fields, never a prompt.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Dict, List

from .. import osm

PHONE_RX = re.compile(r"[^0-9+()\-. /]")
URL_RX = re.compile(r"^https?://[^\s<>\"']{4,200}$", re.I)


def clean_line(s: Any, cap: int) -> str:
    out = "".join(ch for ch in str(s or "") if unicodedata.category(ch) not in ("Cc", "Cf") or ch in "\r\n\t")
    return " ".join(out.split())[:cap]


def clean_text(s: Any, cap: int) -> str:
    """Several lines allowed (event notes), same character filter."""
    lines = [" ".join("".join(ch for ch in ln if unicodedata.category(ch) not in ("Cc", "Cf")).split())
             for ln in str(s or "").replace("\r", "").split("\n")]
    return "\n".join(lines).strip()[:cap]


def _phone(tags: Dict[str, Any]) -> str:
    raw = str(tags.get("contact:phone") or tags.get("phone") or "").split(";")[0]
    return " ".join(PHONE_RX.sub("", raw).split())[:30]


def _web(tags: Dict[str, Any]) -> str:
    raw = str(tags.get("contact:website") or tags.get("website") or "").split(";")[0].strip()
    return raw if URL_RX.match(raw) else ""


def candidate(hit: Dict[str, Any]) -> Dict[str, Any]:
    """One Nominatim hit -> `{place, notes, label}`: `place` for the event's location field, `notes` for its description."""
    addr = hit.get("address") if isinstance(hit.get("address"), dict) else {}
    tags = hit.get("extratags") if isinstance(hit.get("extratags"), dict) else {}
    name = clean_line(hit.get("name") or str(hit.get("display_name") or "").split(",")[0], 80)
    road = clean_line(addr.get("road") or addr.get("pedestrian") or addr.get("square") or "", 80)
    if road and addr.get("house_number"):
        road = f"{road} {clean_line(addr['house_number'], 12)}"
    city = clean_line(addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or "", 60)
    town = " ".join(x for x in (clean_line(addr.get("postcode") or "", 12), city) if x)
    parts: List[str] = []
    for v in (name, road, town):
        if v and v not in parts:
            parts.append(v)
    place = ", ".join(parts)[:200]
    notes: List[str] = []
    if _phone(tags):
        notes.append(f"Tel: {_phone(tags)}")
    if _web(tags):
        notes.append(f"Web: {_web(tags)}")
    hours = clean_line(tags.get("opening_hours") or "", 160)
    if hours:
        notes.append(f"Hours: {hours}")
    t, i = clean_line(hit.get("osm_type") or "", 10), clean_line(hit.get("osm_id") or "", 20)
    if t in ("node", "way", "relation") and i.isdigit():
        notes.append(f"https://www.openstreetmap.org/{t}/{i}")
    return {"place": place, "notes": "\n".join(notes)[:800], "label": name or place}


async def lookup(query: str, limit: int = 3) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for hit in await osm.search_places(query, limit):
        c = candidate(hit)
        if c["place"] and c["place"] not in [x["place"] for x in out]:
            out.append(c)
    return out
