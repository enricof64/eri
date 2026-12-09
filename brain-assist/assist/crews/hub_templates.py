# SPDX-License-Identifier: AGPL-3.0-only
"""The crew templates the gallery offers (SPEC §854.18): the `crews` of every configured Hub index (the cached copy of
`hub/discovery.py`: conditional refresh, size caps and offline fallback are its), each rebuilt and validated by
`model.clean_template`, plus the shipped `coding` template when no hub supplies one (a server with no network still has it)."""
from __future__ import annotations

import logging
from typing import Any, Dict, List

from . import autotranslate, model

log = logging.getLogger("brain-assist.crews.hub_templates")


async def listing(lang: Any = None) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    try:
        from ..hub import discovery
        data = await discovery.corpus()
    except Exception as e:                               # a hub problem never takes the templates away
        log.info("crew templates: hub not read (%s)", type(e).__name__)
        data = {}
    for hid, hub in (data.get("hubs") or {}).items():
        for c in (hub.get("crews") or [])[:model.TEMPLATES_MAX]:
            c = model.clean_template(c)                  # the cache is a file: validated again on the way out
            if c and c["id"] not in seen:
                seen.add(c["id"])
                out.append({**c, "lang": "en", "hub": hid, "official": bool(hub.get("official"))})
    if "coding" not in seen:
        out.append({**model.CODING_TEMPLATE, "lang": "en"})
    return autotranslate.apply(out, lang)
