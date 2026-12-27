# SPDX-License-Identifier: MPL-2.0
"""Settings of the ingest: block `people_ingest` of the notification preferences file. Off until the person turns it on."""
from __future__ import annotations

from typing import Any, Dict

from .. import notify
from ..errors import ApiError
from . import rules

BLOCK = "people_ingest"
DEFAULTS: Dict[str, Any] = {"enabled": False, "sources": {s: False for s in rules.SOURCES}, "window_days": 14, "summaries": False}   # each source is its own opt-in
WINDOW = (1, 60)


def get(user_id: str) -> Dict[str, Any]:
    raw = notify.user_section(user_id, BLOCK)
    out: Dict[str, Any] = {"enabled": raw.get("enabled") is True, "sources": dict(DEFAULTS["sources"]),
                           "window_days": DEFAULTS["window_days"], "summaries": raw.get("summaries") is True}
    for s in rules.SOURCES:
        if isinstance((raw.get("sources") or {}).get(s), bool):
            out["sources"][s] = raw["sources"][s]
    v = raw.get("window_days")
    if isinstance(v, int) and not isinstance(v, bool):
        out["window_days"] = max(WINDOW[0], min(WINDOW[1], v))
    return out


async def put(user_id: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    cur = get(user_id)
    block: Dict[str, Any] = {}
    for k, v in (fields or {}).items():
        if v is None:
            continue
        if k in ("enabled", "summaries"):
            if not isinstance(v, bool):
                raise ApiError(422, f"people_ingest.{k}", f"{k} must be true or false")
            block[k] = v
        elif k == "sources":
            if not isinstance(v, dict) or any(s not in rules.SOURCES or not isinstance(b, bool) for s, b in v.items()):
                raise ApiError(422, "people_ingest.sources", f"sources: {{{', '.join(rules.SOURCES)}: true|false}}")
            block[k] = {**cur["sources"], **v}
        elif k == "window_days":
            if not isinstance(v, int) or isinstance(v, bool) or not WINDOW[0] <= v <= WINDOW[1]:
                raise ApiError(422, "people_ingest.window", f"window_days: an integer between {WINDOW[0]} and {WINDOW[1]}")
            block[k] = v
        else:
            raise ApiError(422, "people_ingest.unknown", f"unknown setting '{str(k)[:40]}'")
    if block:
        await notify.set_user_section(user_id, BLOCK, block)
    return get(user_id)


def users() -> list:
    return [u for u in notify.users_with_prefs() if notify.user_section(u, BLOCK).get("enabled") is True]
