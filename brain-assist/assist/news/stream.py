# SPDX-License-Identifier: AGPL-3.0-only
"""The filtered stream: stories of the last hours, ranked, for one person.

A story is `low` (kept, shown only on request) when the model flagged it as
junk, when its ranked score is under the person's `min_score`, or when its
feed already filled its cap for the day. `hidden` stories are the ones the
person dismissed.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from . import rank, store

FEEDBACK_DAYS = 30


def _sources(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for it in items:
        k = it.get("feed") or it.get("url_key") or it["item_id"]
        if k in seen:
            continue
        seen.add(k)
        out.append({"feed": it.get("feed") or "", "url": it.get("url") or "", "item_id": it["item_id"]})
    return out


def view(s: Dict[str, Any], items: List[Dict[str, Any]], priority: List[str]) -> Dict[str, Any]:
    return {"id": s["id"], "title": s.get("title") or "", "url": s.get("url") or "",
            "summary": s.get("summary") or "", "why": s.get("why") or "",
            "section": s.get("section") or "", "score": s.get("score") or 0,
            "rank": s.get("rank", float(s.get("score") or 0)),
            "published": s.get("published"), "sources": _sources(items),
            "state": s.get("state") or "new", "feedback": s.get("feedback"),
            "priority": (s.get("section") or "").lower() in {x.lower() for x in priority},
            "low": bool(s.get("low")),
            "image": next((it["image"] for it in items if it.get("image")), None),
            # the same image through this server (§100): what the clients load
            "image_url": f"/v1/news/image/{s['id']}" if any(it.get("image") for it in items) else None,
            "topic": s.get("topic") or None}


def ranked(uid: str, p: Dict[str, Any], hours: float = 48) -> List[Dict[str, Any]]:
    """Every classified story of the window, ranked, `low` decided; views."""
    rows = store.stories(uid, time.time() - hours * 3600)
    by_story = store.items_of(uid, [r["id"] for r in rows])
    w_sec, w_feed = rank.weights(store.feedback_since(uid, time.time() - FEEDBACK_DAYS * 86400))
    subtopics = p.get("subtopics", {})
    for r in rows:
        items = by_story.get(r["id"]) or []
        r["sources"] = _sources(items)
        r["rank"] = rank.rank_value(r, [x["feed"] for x in r["sources"] if x["feed"]], w_sec, w_feed)
        r["low"] = bool(r.get("junk")) or r["rank"] < p["min_score"]

        # Normalize topic based on current subtopics
        r_section = r.get("section") or ""
        r_topic = r.get("topic")
        if r_topic and r_section in subtopics:
            # Check if topic is still configured for this section (case-insensitive)
            canonical_topic = next((t for t in subtopics[r_section] if t.lower() == r_topic.lower()), None)
            r["topic"] = canonical_topic
        else:
            r["topic"] = None

    visible = [r for r in rows if not r["low"] and r.get("state") != "hidden"]
    _kept, over = rank.cap_per_source(visible, p["per_source_cap"])
    for r in over:
        r["low"] = True
    ordered = rank.order(rows, p["priority_sections"], p["sections"])
    return [view(r, by_story.get(r["id"]) or [], p["priority_sections"]) for r in ordered]


def build(uid: str, p: Dict[str, Any], *, include_low: bool = False, include_hidden: bool = False,
          section: Optional[str] = None, limit: int = 60) -> Dict[str, Any]:
    allv = ranked(uid, p)
    low = sum(1 for s in allv if s["low"] and s["state"] != "hidden")
    hidden = sum(1 for s in allv if s["state"] == "hidden")
    out = [s for s in allv
           if (include_low or not s["low"]) and (include_hidden or s["state"] != "hidden")
           and (not section or s["section"].lower() == section.lower())]

    # Apply topic grouping if section is specified
    if section:
        section_lower = section.lower()
        canonical_section = next((s for s in p["sections"] if s.lower() == section_lower), None)
        if canonical_section:
            subtopics = p.get("subtopics", {})
            topics = subtopics.get(canonical_section, [])
            out = rank.group_topics(out, topics)

    return {"sections": p["sections"], "priority_sections": p["priority_sections"],
            "subtopics": p.get("subtopics", {}),
            "stories": out[:max(1, min(200, limit))], "low_count": low, "hidden_count": hidden}


def one(uid: str, p: Dict[str, Any], sid: int) -> Optional[Dict[str, Any]]:
    return next((s for s in ranked(uid, p, hours=24 * 30) if s["id"] == sid), None)
