# SPDX-License-Identifier: MPL-2.0
"""Per-person settings of the proactivity about people (roadmap C3): block `people_proactive` of the notification preferences
file (the same lock and atomic write as the other blocks). Everything is off until the person turns it on, and a contact
produces nothing until the person opted THAT contact in."""
from __future__ import annotations

import re
from typing import Any, Dict

from .. import notify
from ..errors import ApiError
from . import rules

BLOCK = "people_proactive"
DEFAULTS: Dict[str, Any] = {"enabled": False, "quiet_start": "21:00", "quiet_end": "08:00", "max_per_day": 2,
                            "birthday_lead_days": 3}
LIMITS = {"max_per_day": (1, rules.HARD_MAX_PER_DAY), "birthday_lead_days": (1, 14)}
CADENCE = (7, 365)
DEFAULT_CADENCE = 60
PEOPLE_MAX = 200
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_ID = re.compile(r"^\d{1,12}$")


def _person_entry(v: Any) -> Dict[str, Any]:
    v = v if isinstance(v, dict) else {}
    cad = v.get("cadence_days")
    cad = cad if isinstance(cad, int) and not isinstance(cad, bool) and CADENCE[0] <= cad <= CADENCE[1] else DEFAULT_CADENCE
    kinds = [k for k in rules.KINDS if k in (v.get("kinds") or rules.KINDS)] or list(rules.KINDS)
    return {"cadence_days": cad, "kinds": kinds}


def get(user_id: str) -> Dict[str, Any]:
    raw = notify.user_section(user_id, BLOCK)
    out: Dict[str, Any] = dict(DEFAULTS)
    if isinstance(raw.get("enabled"), bool):
        out["enabled"] = raw["enabled"]
    for k in ("quiet_start", "quiet_end"):
        if isinstance(raw.get(k), str) and _HHMM.match(raw[k]):
            out[k] = raw[k]
    for k, (lo, hi) in LIMITS.items():
        v = raw.get(k)
        if isinstance(v, int) and not isinstance(v, bool):
            out[k] = max(lo, min(hi, v))
    out["people"] = {str(k): _person_entry(v) for k, v in (raw.get("people") or {}).items()
                     if _ID.match(str(k))}
    return out


async def put(user_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    block: Dict[str, Any] = {}
    for k, v in (fields or {}).items():
        if v is None:
            continue
        if k == "enabled":
            if not isinstance(v, bool):
                raise ApiError(422, "people_proactive.enabled", "enabled must be true or false")
            block[k] = v
        elif k in ("quiet_start", "quiet_end"):
            if not isinstance(v, str) or not _HHMM.match(v):
                raise ApiError(422, f"people_proactive.{k}", f"{k} must be HH:MM")
            block[k] = v
        elif k in LIMITS:
            lo, hi = LIMITS[k]
            if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
                raise ApiError(422, f"people_proactive.{k}", f"{k}: an integer between {lo} and {hi}")
            block[k] = v
        elif k == "people":
            if not isinstance(v, dict):
                raise ApiError(422, "people_proactive.people", "people: {person id: {cadence_days, kinds} | null}")
            cur = get(user_id)["people"]
            for pid, entry in v.items():
                if not _ID.match(str(pid)):
                    raise ApiError(422, "people_proactive.person", "a person id is a number")
                if entry is None:
                    cur.pop(str(pid), None)
                    continue
                if not isinstance(entry, dict):
                    raise ApiError(422, "people_proactive.person", "a person's entry is an object")
                cad = entry.get("cadence_days", cur.get(str(pid), {}).get("cadence_days", DEFAULT_CADENCE))
                if not isinstance(cad, int) or isinstance(cad, bool) or not CADENCE[0] <= cad <= CADENCE[1]:
                    raise ApiError(422, "people_proactive.cadence", f"cadence_days: an integer between {CADENCE[0]} and {CADENCE[1]}")
                kinds = entry.get("kinds", cur.get(str(pid), {}).get("kinds", list(rules.KINDS)))
                if not isinstance(kinds, list) or not kinds or any(x not in rules.KINDS for x in kinds):
                    raise ApiError(422, "people_proactive.kinds", f"kinds: a non-empty list of {', '.join(rules.KINDS)}")
                cur[str(pid)] = {"cadence_days": cad, "kinds": [x for x in rules.KINDS if x in kinds]}
            if len(cur) > PEOPLE_MAX:
                raise ApiError(422, "people_proactive.too_many", f"at most {PEOPLE_MAX} people")
            block["people"] = cur
        else:
            raise ApiError(422, "people_proactive.unknown", f"unknown setting '{str(k)[:40]}'")
    if block:
        await notify.set_user_section(user_id, BLOCK, block)
    return get(user_id)


def users() -> list:
    return [u for u in notify.users_with_prefs() if notify.user_section(u, BLOCK).get("enabled") is True]
