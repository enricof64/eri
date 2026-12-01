# SPDX-License-Identifier: AGPL-3.0-only
"""From an export's items to «units» the local model reads (SPEC §234). PURE.

A unit is what ONE conversation (or one day of Gemini prompts, or one note) says ABOUT THE PERSON:
only what the PERSON wrote. What the assistant answered is not a fact about the person (the same
reason `memory_end` filters numbers the assistant wrote), tool and system turns are dropped, and
the active branch of a ChatGPT tree is followed from `current_node` with a cycle guard.
Everything here treats the item as hostile: tolerant of missing and mistyped fields, bounded, and
returning None rather than raising.

Formats are tolerant AND unverified against real exports (OpenAI publishes no schema; see the SPEC).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional

from . import importer as imp

TURN_CHARS = 800            # one user message, cut
UNIT_TURNS = 12             # user messages kept per conversation
UNIT_CHARS = 6000
MIN_UNIT_CHARS = 60         # fewer characters of the person's own words: nothing to learn
MAX_WALK = 5000             # nodes visited in a ChatGPT tree
_FIRST_PERSON = re.compile(
    r"\b(i|i'm|i've|i'd|my|me|mine|we|our|ho|sono|mi|mio|mia|miei|mie|io|noi|nostro|nostra|abito|vivo|lavoro|"
    r"je|j'|mon|ma|mes|moi|nous|notre|ich|mein|meine|yo|mi)\b", re.I)
_CODE_FENCE = re.compile(r"```.*?```", re.S)


def _clean(v: Any, limit: int = TURN_CHARS) -> Optional[str]:
    return imp.clean_text(v, limit) if isinstance(v, str) else None


def _day(ts: Any) -> str:
    """YYYY-MM-DD of a unix timestamp or an ISO string, or `unknown`."""
    try:
        if isinstance(ts, (int, float)) and not isinstance(ts, bool) and 0 < ts < 4_102_444_800:
            return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
        if isinstance(ts, str) and re.match(r"^\d{4}-\d{2}-\d{2}", ts):
            return ts[:10]
    except (OverflowError, OSError, ValueError):
        pass
    return "unknown"


def _unit(uid: str, kind: str, day: str, turns: List[str], basis: str = "inferred") -> Optional[Dict[str, Any]]:
    turns = [t for t in turns if t][:UNIT_TURNS]
    text = " ¶ ".join(turns)[:UNIT_CHARS]
    if len(text) < (20 if kind == "profile" else MIN_UNIT_CHARS):      # a profile is short by nature
        return None
    if kind == "chat":
        # the cheap pre-filter: no first-person statement in what the person wrote = a task, not a fact
        if not _FIRST_PERSON.search(_CODE_FENCE.sub(" ", text)):
            return None
    return {"id": uid[:40], "kind": kind, "day": day, "text": text, "basis": basis}


def _text_parts(content: Any) -> List[str]:
    """The string parts of a ChatGPT `content` (a part may be a dict: an image, a file)."""
    if not isinstance(content, dict):
        return []
    parts = content.get("parts")
    if isinstance(parts, list):
        return [p for p in parts if isinstance(p, str)]
    t = content.get("text")
    return [t] if isinstance(t, str) else []


def chatgpt_units(conv: Any) -> List[Dict[str, Any]]:
    """One ChatGPT conversation -> its chat unit AND, if the custom-instructions block («about you») is
    in it, a profile unit (the person's own text, basis stated). The block is repeated in every
    conversation made while custom instructions were on: the caller keeps it once (`dedupe_profiles`)."""
    if not isinstance(conv, dict) or not isinstance(conv.get("mapping"), dict):
        return []
    mapping = conv["mapping"]
    node = conv.get("current_node")
    chain: List[Dict[str, Any]] = []
    seen = set()
    while isinstance(node, str) and node in mapping and node not in seen and len(seen) < MAX_WALK:
        seen.add(node)
        n = mapping[node]
        if not isinstance(n, dict):
            break
        msg = n.get("message")
        if isinstance(msg, dict):
            chain.append(msg)
        node = n.get("parent")
    chain.reverse()
    turns: List[str] = []
    about: List[str] = []
    for m in chain:
        author = (m.get("author") or {}).get("role") if isinstance(m.get("author"), dict) else None
        meta = m.get("metadata") if isinstance(m.get("metadata"), dict) else {}
        content = m.get("content")
        if author == "user":
            if meta.get("is_visually_hidden_from_conversation"):
                continue
            t = _clean(" ".join(_text_parts(content)))
            if t:
                turns.append(t)
        elif author == "system" and isinstance(content, dict) and content.get("content_type") == "user_editable_context":
            for k in ("user_profile", "user_instructions"):
                t = _clean(content.get(k), TURN_CHARS * 2)
                if t:
                    about.append(t)
    day = _day(conv.get("create_time"))
    cid = str(conv.get("conversation_id") or conv.get("id") or conv.get("title") or "")[:30]
    return [u for u in (_unit("p-" + cid, "profile", day, about, "stated_by_user") if about else None,
                        _unit("c-" + cid, "chat", day, turns)) if u]


def chatgpt_unit(conv: Any) -> Optional[Dict[str, Any]]:
    """The chat unit of a conversation (kept for callers that want one)."""
    us = chatgpt_units(conv)
    return us[-1] if us else None


def dedupe_profiles(units: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Profile units with the same text (the custom instructions, repeated in every conversation) once."""
    seen, out = set(), []
    for u in units:
        if u["kind"] == "profile":
            key = u["text"]
            if key in seen:
                continue
            seen.add(key)
        out.append(u)
    return out


def claude_unit(conv: Any) -> Optional[Dict[str, Any]]:
    """One Claude conversation: a linear list of messages; `human` ones only."""
    if not isinstance(conv, dict):
        return None
    msgs = conv.get("chat_messages") if isinstance(conv.get("chat_messages"), list) else conv.get("messages")
    if not isinstance(msgs, list):
        return None
    turns: List[str] = []
    for m in msgs[:2000]:
        if not isinstance(m, dict) or m.get("sender", m.get("role")) not in ("human", "user"):
            continue
        t = m.get("text")
        if not isinstance(t, str):
            blocks = m.get("content")
            t = " ".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text"
                         and isinstance(b.get("text"), str)) if isinstance(blocks, list) else ""
        t = _clean(t)
        if t:
            turns.append(t)
    cid = str(conv.get("uuid") or conv.get("id") or conv.get("name") or "")[:30]
    return _unit("c-" + cid, "chat", _day(conv.get("created_at")), turns)


_PROMPTED = re.compile(r"^(?:Prompted|Hai chiesto|Demandé|Gefragt)\s+(.+)$", re.S)


def gemini_units(items: Iterator[Any]) -> Iterator[Dict[str, Any]]:
    """Takeout «My Activity / Gemini Apps»: one item per prompt (`title`: «Prompted …»); a day is a unit."""
    day, turns = None, []
    for it in items:
        if not isinstance(it, dict) or not isinstance(it.get("title"), str):
            continue
        m = _PROMPTED.match(unicodedata.normalize("NFKC", it["title"]))
        t = _clean(m.group(1)) if m else None
        if not t:
            continue
        d = _day(it.get("time"))
        if day is not None and d != day:
            u = _unit("g-" + day, "chat", day, turns)
            if u:
                yield u
            turns = []
        day = d
        turns.append(t)
    if day is not None:
        u = _unit("g-" + day, "chat", day, turns)
        if u:
            yield u


# ── calendar: no model, a plain parse ───────────────────────────────────────
_FREQ = {"DAILY": "daily", "WEEKLY": "weekly", "MONTHLY": "monthly", "YEARLY": "yearly"}
MAX_EVENTS = 400


def ics_candidates(text: str) -> Dict[str, Any]:
    """Recurring events of a calendar -> an object shaped like schema v1 (`facts`, basis `inferred`): a
    routine is a fact about the person, a one-off past event is not. The validator still runs on it."""
    text = re.sub(r"\r?\n[ \t]", "", text)             # unfold
    facts: List[Dict[str, Any]] = []
    seen = set()
    for ev in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, re.S)[:MAX_EVENTS]:
        summary = re.search(r"^SUMMARY[^:]*:(.*)$", ev, re.M)
        rule = re.search(r"^RRULE:(.*)$", ev, re.M)
        if not summary or not rule:
            continue
        freq = re.search(r"FREQ=(\w+)", rule.group(1))
        name = _clean(summary.group(1).replace("\\,", ",").replace("\\n", " "), 120)
        if not name or not freq or freq.group(1) not in _FREQ or name.lower() in seen:
            continue
        seen.add(name.lower())
        facts.append({"category": "routines", "key": None, "cardinality": "multiple",
                      "text": f"Has a {_FREQ[freq.group(1)]} recurring event: {name}.", "status": "current",
                      "basis": "inferred", "confidence": "medium", "first_seen": None, "last_seen": None,
                      "evidence": None})
    return {"eri_import_version": imp.VERSION, "source": {"assistant": "other"}, "facts": facts}
