# SPDX-License-Identifier: MPL-2.0
"""Optional re-extraction of OLD graph cache rows with the current prompt (SPEC 827). OFF by default.

A prompt change never invalidates the cache (the hit test is `md5(text)`): new or changed notes get the new prompt and
old rows keep their stamp. This job lets the owner migrate the old rows gradually, WORST FIRST, inside a nightly window
and under a call budget, so the GPU is never taken for a bulk re-run:

* `GRAPH_BACKFILL=on` enables it (the route refuses otherwise); `GRAPH_BACKFILL_WINDOW` (default `01:00-02:15`, host
  clock; the nightly eval owns 02:20-04:30) and `GRAPH_BACKFILL_BUDGET` (default 150 notes per run) bound it.
* rows are ordered by `quality_score` (junk entities, generic relations, the generic `Entity` type, links to the owner):
  a row below `GRAPH_BACKFILL_MIN_SCORE` (default 3) is never touched; the worst rows go first.
  Measured 2026-12-02 on the real cache (7,073 memory rows): 4,963 rows score >= 3 and 2,286 score >= 6.
* one call at a time (the shared model is the daily driver). `dry_run` only counts and prices.
Cron line (not installed): `20 1 * * *  curl -s -X POST -H "Authorization: Bearer $BRAIN_ADMIN_TOKEN" "$ERI_BRAIN_API_URL/v1/graph/backfill"`.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from typing import List, Optional, Tuple

from . import graph_extract as ge

#: measured 2026-12-02 on `local-nothink` (qwen38-27b) with the g2 prompt: ~2 s per note, ~0.45k tokens in, ~0.1k out
SECONDS_PER_NOTE = 2.0


def enabled() -> bool:
    return os.getenv("GRAPH_BACKFILL", "").strip().lower() in ("1", "on", "true", "yes")


def budget() -> int:
    try:
        return max(0, int(os.getenv("GRAPH_BACKFILL_BUDGET", "150")))
    except ValueError:
        return 150


def in_window(now: Optional[datetime] = None, window: Optional[str] = None) -> bool:
    w = (window or os.getenv("GRAPH_BACKFILL_WINDOW", "01:00-02:15")).strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", w)
    if not m:
        return False
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    now = now or datetime.now()
    t = now.hour * 60 + now.minute
    return a <= t < b if a <= b else (t >= a or t < b)


def quality_score(entities, relations, owner: str = "") -> int:
    """How much a cached extraction suffers from the defects the prompt fixes; 0 = nothing to gain."""
    ents = [e for e in (entities or []) if isinstance(e, dict)]
    rels = [r for r in (relations or []) if isinstance(r, dict)]
    score = 0
    for e in ents:
        if ge.junk_reason(e.get("name", "")):
            score += 3
        if e.get("type") in (None, "", "Entity"):
            score += 1
    for r in rels:
        canon, _ = ge.canon_relation(r.get("relation", ""))
        if canon == "related_to":
            score += 1
        if r.get("relation") not in ge.RELATIONS:
            score += 1
    o = ge._fold(owner)
    if o and rels:
        score += sum(1 for r in rels if ge._fold(r.get("source", "")) == o or ge._fold(r.get("target", "")) == o)
    return score


def min_score() -> int:
    try:
        return max(1, int(os.getenv("GRAPH_BACKFILL_MIN_SCORE", "3")))
    except ValueError:
        return 3


def pick(rows: List[Tuple[str, str, list, list]], limit: int, threshold: Optional[int] = None) -> List[Tuple[int, str, str]]:
    """rows = (memory_id, user_id, entities, relations) -> [(score, memory_id, user_id)] worst first, score >= threshold only
    (`GRAPH_BACKFILL_MIN_SCORE`, default 3 = one junk entity, or three generic/free-text relations)."""
    scored = []
    t = threshold if threshold is not None else min_score()
    for mid, uid, ents, rels in rows:
        s = quality_score(ents, rels, (uid or "").title())
        if s >= t:
            scored.append((s, mid, uid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return scored[:limit]


def estimate(pending: int, per_run: Optional[int] = None) -> dict:
    per_run = per_run if per_run is not None else budget()
    return {"pending_rows": pending, "calls": pending, "gpu_minutes": round(pending * SECONDS_PER_NOTE / 60, 1),
            "nights_at_budget": (pending + per_run - 1) // per_run if per_run else None}
