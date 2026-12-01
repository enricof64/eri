# SPDX-License-Identifier: AGPL-3.0-only
"""The shorter «one moment» cue for turns known to be slow (SPEC §224).

The cue itself is the phone's (§41, §161.4: the person's own earcon pack, played
when a `status` arrives or after `ackAfterMs` of nothing). The server only
knows, from the router, that a turn will call a slow tool; for those turns it
sends ONE `ack_hint {turn_id, after_ms}` so the client may play its cue earlier
than its default. Truthful: only when a tool that really takes seconds is on
this turn's route and is offered. Never for the others, never twice in a turn.

``VOICE_ACK_HINT=1`` turns it on (default off). ``VOICE_ACK_AFTER_MS`` is the
default delay (1200, from docs/design/2026-11-15-voice-speculation-and-fillers.md
§4.2); ``VOICE_ACK_AFTER_MS_<SURFACE>`` overrides it for `ASSIST` (the pill),
`CHAT`, `CAR`.
"""
from __future__ import annotations

import os
import re
from typing import Optional, Sequence

DEFAULT_AFTER_MS = 1200
MIN_AFTER_MS, MAX_AFTER_MS = 300, 5000

# a narrower «web» than the router's group (which also matches «cos'è», «aperto»)
_WEB = re.compile(r"\b(?:cerca|cercami|google|su internet|in rete|notizi\w*|news|prezzo|quanto costa|"
                  r"chi ha vinto|risultat\w*)\b", re.I)
_TIMER = re.compile(r"\b(?:timer|conto alla rovescia|countdown|svegliami tra)\b", re.I)


def enabled() -> bool:
    return os.getenv("VOICE_ACK_HINT", "0").strip().lower() in ("1", "true", "yes", "on")


def after_ms(surface: str) -> int:
    for name in (f"VOICE_ACK_AFTER_MS_{(surface or '').upper()}", "VOICE_ACK_AFTER_MS"):
        raw = os.getenv(name, "").strip()
        if raw:
            try:
                return max(MIN_AFTER_MS, min(int(raw), MAX_AFTER_MS))
            except ValueError:
                continue
    return DEFAULT_AFTER_MS


def surface_of(client: str, mode: str = "") -> str:
    return "car" if mode == "car" else (client or "assist")


def predicted_slow_tool(text: str, device_tools: Sequence[str] = (),
                        server_allowed: Optional[Sequence[str]] = None,
                        device_allowed: Optional[Sequence[str]] = None) -> Optional[str]:
    """The slow tool this text will most likely call, or None. Decided from the
    router's groups on the final transcript; a tool the turn is not offered
    (a pill profile's closed set) does not count."""
    from . import router
    r = router.route(text, list(device_tools))
    srv = set(r.server_tools if server_allowed is None else
              [n for n in r.server_tools if n in server_allowed])
    dev = set(r.device_tools if device_allowed is None else
              [n for n in r.device_tools if n in device_allowed])
    writes = bool(router.WRITE_VERBS.search(text or ""))
    if "calendar" in r.groups and "calendar_list" in srv and not writes:
        return "calendar_list"
    if "camera" in r.groups and "camera_look" in srv:
        return "camera_look"
    if _WEB.search(text or "") and "web_search" in srv:
        return "web_search"
    if _TIMER.search(text or "") and "set_timer" in dev:
        return "set_timer"
    return None
