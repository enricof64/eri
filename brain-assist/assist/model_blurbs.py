# SPDX-License-Identifier: AGPL-3.0-only
"""One-line descriptions of the chat models for the picker (SPEC §723).

A registry row may carry `description` (a string, or `{"it": ..., "en": ...}`); that always wins. Without one, a
model whose NAME says what kind of model it is gets a short sentence about that kind and nothing more: «Flash» is a
fast and cheap tier, «Opus» the top Claude tier. A model whose name says nothing gets no description (the picker then
shows only its tag and price). Nothing here states a capability, a score or a price: those come from the registry.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

MAX = 120

# (pattern on the lower-cased label + id, {it, en}); the first match wins, order = most specific first
_RULES: Tuple[Tuple[re.Pattern, Dict[str, str]], ...] = tuple((re.compile(p), d) for p, d in (
    (r"\bopus\b", {"it": "Il più capace della famiglia Claude, per compiti lunghi e difficili",
                   "en": "The most capable Claude model, for long and hard tasks"}),
    (r"\bsonnet\b", {"it": "Equilibrio fra qualità, velocità e costo nella famiglia Claude",
                     "en": "The balanced Claude model: quality, speed and cost"}),
    (r"\bhaiku\b", {"it": "Il più veloce ed economico della famiglia Claude",
                    "en": "The fastest and cheapest Claude model"}),
    (r"flashx|\bflash\b|\bmini\b|\blite\b", {"it": "Versione veloce ed economica, per le domande di ogni giorno",
                                              "en": "A fast, low-cost tier for everyday questions"}),
    (r"\bmax\b|\bprime\b|\bpro\b", {"it": "Versione di punta della famiglia, per i compiti più impegnativi",
                                    "en": "The flagship tier of its family, for the most demanding tasks"}),
))


def clean(raw: Any) -> Optional[Dict[str, str]]:
    """A registry file's `description` → `{it?, en?}` (each ≤ MAX chars), or None. Invalid shapes are ignored."""
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()[:MAX]
        return {"it": s, "en": s}
    if isinstance(raw, dict):
        out = {k: str(raw[k]).strip()[:MAX] for k in ("it", "en") if isinstance(raw.get(k), str) and raw[k].strip()}
        return out or None
    return None


def lookup(label: str, model_id: str, explicit: Optional[Dict[str, str]] = None) -> Optional[Dict[str, str]]:
    """The description to show: the explicit one, else the tier of the name, else None."""
    if explicit:
        return dict(explicit)
    name = f"{label} {model_id}".lower()
    for rx, d in _RULES:
        if rx.search(name):
            return dict(d)
    return None
