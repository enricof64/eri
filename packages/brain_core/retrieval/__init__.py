# SPDX-License-Identifier: AGPL-3.0-only
"""Primitive di fusione per il retrieval multi-sorgente del Second Brain.

    from brain_core.retrieval import normalise_by_scope

Vive qui, e non dentro `mem0-api/server.py`, per la ragione banale che dentro
server.py non era collaudabile: importarlo tira su FastAPI, mem0 e psycopg2.
La fusione dei ranking è la parte di /v1/ask che ha sbagliato in silenzio per
mesi, quindi è esattamente quella che deve avere dei test.
"""
from .aggregate import aggregate_intent, aggregate_notice
from .calendar_layer import (
    MAX_EVENTS,
    calendar_sources,
    dedup_key,
    event_mentions,
    event_text,
    events_to_items,
    window_iso,
)
from .fusion import (
    coarse_rank,
    content_key,
    normalise_by_scope,
    rerank_informative,
    rrf_score,
)
from .timeframe import (
    CALENDAR_TERMS,
    RETRO_BACK_DAYS,
    RETROSPECTIVE_PATTERNS,
    Timeframe,
    calendar_window,
    content_terms,
    fold_text,
    has_calendar_intent,
    is_retrospective,
    parse_timeframe,
)

__all__ = [
    # counts, totals, «all of them»: search cannot answer them (SPEC §121)
    "aggregate_intent",
    "aggregate_notice",
    "coarse_rank",
    "content_key",
    "normalise_by_scope",
    "rerank_informative",
    "rrf_score",
    # Layer calendario: dall'espressione temporale della domanda agli eventi.
    # La similarità non risponde a «questa settimana», serve un intervallo.
    "CALENDAR_TERMS",
    "MAX_EVENTS",
    "RETRO_BACK_DAYS",
    "RETROSPECTIVE_PATTERNS",
    "Timeframe",
    "calendar_sources",
    "calendar_window",
    "content_terms",
    "dedup_key",
    "event_mentions",
    "event_text",
    "events_to_items",
    "fold_text",
    "has_calendar_intent",
    "is_retrospective",
    "parse_timeframe",
    "window_iso",
]
