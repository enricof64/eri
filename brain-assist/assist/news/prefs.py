# SPDX-License-Identifier: AGPL-3.0-only
"""The person's ERI News settings, block `news` of the notification prefs file
(`notify.user_section`, same lock and atomic write as ERI Agenda's).

- `enabled`: the stream is polled and the newsletter is sent (default off:
  a person turns it on after linking FreshRSS);
- `sections`: the sections a story is filed under, in display order;
- `priority_sections`: always on top (stream and newsletter);
- `filters`: rules in words («Calcio: solo risultati, niente mercato»),
  read by the classifier as the person's instructions about THEIR feeds;
- `include_topics` / `exclude_topics`: short lists, same use;
- `subtopics`: {section: [topic, …]} sub-topics inside a section (at most 10 each); the classifier tags a story with one, the section view groups them first;
- `min_score`: the stream shows stories scored at least this (0-3);
- `per_source_cap`: at most this many visible stories per feed and day;
- `digest_max`: stories in a newsletter edition (main body cap, default 14, 3-30);
- `edition`: how the newsletter is edited (`edition.select`): `top_stories` (3) leads,
  `section_quota` (2) items per section, `quotas` {section: n} overrides, `corner_sections`
  ([Sport]) kept to `corner_max` (2) items scored >= `corner_min_score` (3) at the end,
  `spoken_script` (off) also writes a ~90 s spoken version;
- `editions`: `morning` / `evening`, each with a time and an on/off.
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

from .. import notify
from ..errors import ApiError

BLOCK = "news"
DEFAULT_SECTIONS = ("Mondo", "Italia", "Economia", "Tecnologia", "Scienza", "Sport", "Cultura")
EDITIONS = ("morning", "evening")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
MAX_FILTERS = 2000
MAX_LIST = 30
MAX_ITEM = 60
MAX_SUBTOPICS = 10

# The newsletter's editorial rules (edition.select): the defaults suit a general
# reader — a few leads, two items per section, at most two from the «corner».
DEFAULT_EDITION = {
    "top_stories": 3,
    "section_quota": 2,
    "quotas": {},
    "corner_sections": ["Sport"],
    "corner_max": 2,
    "corner_min_score": 3,
    "spoken_script": False,
}


def _default_time(edition: str) -> str:
    env = "NEWS_MORNING_TIME" if edition == "morning" else "NEWS_EVENING_TIME"
    v = (os.getenv(env) or "").strip()
    return v if _HHMM.match(v) else ("08:30" if edition == "morning" else "19:00")


def _strs(v: Any, field: str) -> List[str]:
    if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
        raise ApiError(422, f"news.{field}", f"{field}: a list of strings")
    out: List[str] = []
    for s in v:
        s = " ".join(s.split())[:MAX_ITEM]
        if s and s.lower() not in (x.lower() for x in out):
            out.append(s)
    if len(out) > MAX_LIST:
        raise ApiError(422, f"news.{field}", f"{field}: at most {MAX_LIST} entries")
    return out


def _int(v: Any, field: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ApiError(422, f"news.{field}", f"{field}: an integer between {lo} and {hi}")
    return v


_EDITION_INTS = {"top_stories": (0, 6), "section_quota": (0, 6), "corner_max": (0, 4),
                 "corner_min_score": (0, 3)}


def _edition_value(key: str, val: Any) -> Any:
    """One `edition` setting, validated (422 `news.edition` on a bad one)."""
    bad = lambda msg: ApiError(422, "news.edition", f"edition.{key}: {msg}")  # noqa: E731
    if key in _EDITION_INTS:
        lo, hi = _EDITION_INTS[key]
        if isinstance(val, bool) or not isinstance(val, int) or not lo <= val <= hi:
            raise bad(f"an integer between {lo} and {hi}")
        return val
    if key == "quotas":
        if not isinstance(val, dict) or len(val) > MAX_LIST or not all(
                isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 6
                for k, v in val.items()):
            raise bad(f"an object {{section: integer 0-6}}, at most {MAX_LIST}")
        return {" ".join(k.split())[:MAX_ITEM]: v for k, v in val.items() if k.strip()}
    if key == "corner_sections":
        try:
            return _strs(val, "corner_sections")
        except ApiError:
            raise bad(f"a list of at most {MAX_LIST} strings") from None
    if key == "spoken_script":
        if not isinstance(val, bool):
            raise bad("true or false")
        return val
    raise ApiError(422, "news.edition", f"edition: unknown setting «{key}»")


def _edition(v: Any) -> Dict[str, Any]:
    """The stored `edition` block over the defaults; a bad stored value is ignored."""
    out = dict(DEFAULT_EDITION)
    for k, x in (v.items() if isinstance(v, dict) else ()):
        try:
            out[k] = _edition_value(k, x)
        except ApiError:
            pass
    return out


def _editions(v: Any) -> List[Dict[str, Any]]:
    if not isinstance(v, list):
        raise ApiError(422, "news.editions", "editions: a list of {key, time, enabled}")
    out = {}
    for e in v:
        if not isinstance(e, dict) or e.get("key") not in EDITIONS:
            raise ApiError(422, "news.editions", f"editions: key must be one of {', '.join(EDITIONS)}")
        t = e.get("time")
        if t is not None and not (isinstance(t, str) and _HHMM.match(t)):
            raise ApiError(422, "news.editions", "editions: time must be HH:MM")
        out[e["key"]] = {"time": t, "enabled": e.get("enabled")}
    return [{"key": k, **{f: x for f, x in v2.items() if x is not None}} for k, v2 in out.items()]


def get(user_id: str) -> Dict[str, Any]:
    raw = notify.user_section(user_id, BLOCK)

    def lst(k: str, default: Any = ()) -> List[str]:
        v = raw.get(k)
        return [s for s in v if isinstance(s, str)] if isinstance(v, list) else list(default)

    eds_raw = {e.get("key"): e for e in raw.get("editions") or [] if isinstance(e, dict)}
    editions = []
    for k in EDITIONS:
        e = eds_raw.get(k) or {}
        t = e.get("time")
        editions.append({"key": k, "time": t if isinstance(t, str) and _HHMM.match(t) else _default_time(k),
                         "enabled": e.get("enabled") is not False})

    def num(k: str, default: int, lo: int, hi: int) -> int:
        v = raw.get(k)
        return v if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else default

    sections = lst("sections", DEFAULT_SECTIONS) or list(DEFAULT_SECTIONS)
    section_lower = {s.lower(): s for s in sections}

    # Process subtopics: keep only valid sections (case-insensitive match)
    raw_subtopics = raw.get("subtopics")
    subtopics: Dict[str, List[str]] = {}
    if isinstance(raw_subtopics, dict):
        for k, v in raw_subtopics.items():
            k_lower = k.lower()
            canonical_section = section_lower.get(k_lower)
            if canonical_section and isinstance(v, list):
                topics = []
                for topic in v:
                    if isinstance(topic, str):
                        t = " ".join(topic.split())[:MAX_ITEM]
                        if t and t.lower() not in (x.lower() for x in topics):
                            topics.append(t)
                if topics:
                    subtopics[canonical_section] = topics

    return {"enabled": raw.get("enabled") is True,
            "sections": sections,
            "priority_sections": lst("priority_sections"),
            "filters": raw.get("filters") if isinstance(raw.get("filters"), str) else "",
            "include_topics": lst("include_topics"), "exclude_topics": lst("exclude_topics"),
            "subtopics": subtopics,
            "min_score": num("min_score", 2, 0, 3), "per_source_cap": num("per_source_cap", 8, 1, 50),
            "digest_max": num("digest_max", 14, 3, 30), "editions": editions,
            "edition": _edition(raw.get("edition")),
            "default_sections": list(DEFAULT_SECTIONS),
            "conversation_id": raw.get("conversation_id"),
            "last_edition": raw.get("last_edition") if isinstance(raw.get("last_edition"), dict) else None}


async def put(user_id: str, body: Dict[str, Any]) -> Dict[str, Any]:
    block: Dict[str, Any] = {}
    if body.get("enabled") is not None:
        block["enabled"] = bool(body["enabled"])
    for k in ("sections", "priority_sections", "include_topics", "exclude_topics"):
        if body.get(k) is not None:
            block[k] = _strs(body[k], k)
    if "sections" in block and not block["sections"]:
        raise ApiError(422, "news.sections", "sections: at least one")
    if body.get("filters") is not None:
        f = body["filters"]
        if not isinstance(f, str) or len(f) > MAX_FILTERS:
            raise ApiError(422, "news.filters", f"filters: text of at most {MAX_FILTERS} characters")
        block["filters"] = f.strip()

    # Handle subtopics
    if body.get("subtopics") is not None:
        subtopics_in = body["subtopics"]
        if not isinstance(subtopics_in, dict):
            raise ApiError(422, "news.subtopics", "subtopics: an object {section: [topics]}")

        # Get target sections (either from the updated body or from current prefs)
        target_sections = block["sections"] if "sections" in block else get(user_id)["sections"]
        target_lower = {s.lower(): s for s in target_sections}

        subtopics_out: Dict[str, List[str]] = {}
        for key, value in subtopics_in.items():
            key_norm = " ".join(key.split())
            key_lower = key_norm.lower()
            canonical = target_lower.get(key_lower)
            if not canonical:
                raise ApiError(422, "news.subtopics", f"subtopics: «{key}» is not one of the sections")

            topics = _strs(value, "subtopics")
            if len(topics) > MAX_SUBTOPICS:
                raise ApiError(422, "news.subtopics", f"subtopics: at most {MAX_SUBTOPICS} per section")

            if topics:
                subtopics_out[canonical] = topics

        block["subtopics"] = subtopics_out

    for k, lo, hi in (("min_score", 0, 3), ("per_source_cap", 1, 50), ("digest_max", 3, 30)):
        if body.get(k) is not None:
            block[k] = _int(body[k], k, lo, hi)

    if body.get("edition") is not None:
        if not isinstance(body["edition"], dict):
            raise ApiError(422, "news.edition", "edition: an object of settings")
        new = {k: _edition_value(k, v) for k, v in body["edition"].items()}
        block["edition"] = {**get(user_id)["edition"], **new}

    if body.get("editions") is not None:
        cur = {e["key"]: e for e in get(user_id)["editions"]}
        for e in _editions(body["editions"]):
            cur[e["key"]] = {**cur[e["key"]], **e}
        block["editions"] = [cur[k] for k in EDITIONS]
    if block:
        await notify.set_user_section(user_id, BLOCK, block)
    return get(user_id)


async def remember_conversation(user_id: str, cid: str) -> None:
    await notify.set_user_section(user_id, BLOCK, {"conversation_id": cid})


async def remember_edition(user_id: str, edition: Dict[str, Any]) -> None:
    """The latest edition sent (title, «Il punto» lines, conversation), for the widget."""
    await notify.set_user_section(user_id, BLOCK, {"last_edition": edition})


def candidates() -> List[str]:
    """People who turned ERI News on (the jobs then skip who has no FreshRSS)."""
    return [u for u in notify.users_with_prefs() if get(u)["enabled"]]


def model_rules(p: Dict[str, Any]) -> Optional[str]:
    """The person's rules as one text block for the classifier, None if empty."""
    parts = []
    if p.get("filters"):
        parts.append(p["filters"].strip())
    if p.get("include_topics"):
        parts.append("Interessano: " + ", ".join(p["include_topics"]))
    if p.get("exclude_topics"):
        parts.append("Da scartare: " + ", ".join(p["exclude_topics"]))
    return "\n".join(parts) or None
