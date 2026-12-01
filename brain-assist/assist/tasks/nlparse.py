# SPDX-License-Identifier: AGPL-3.0-only
"""Quick add in natural language — the SERVER fallback (SPEC §36.5).

The app parses on the phone first (`QuickAddParser.kt`: offline, instant, it/en);
it asks here only when words are left it could not place («il secondo martedì
del mese prossimo», «dopo la riunione di lunedì»). The model answers JSON;
everything it says is validated like a client write (dates, RRULE, priority),
and a list/label it invents is dropped unless the user already has it.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from .. import llm
from ..config import settings
from ..dates import tz as home_tz
from ..errors import ApiError
from ..lang import default_lang
from .model import clean_changes
from .service import fold

_SYSTEM = (
    "You turn a to-do written in natural language into JSON. Answer with ONE JSON object and "
    "nothing else: {\"title\": str, \"due\": \"YYYY-MM-DD\" or \"YYYY-MM-DDTHH:MM\" or null, "
    "\"list\": str or null, \"labels\": [str], \"priority\": 0|1|2|3, \"rrule\": RFC5545 RRULE "
    "like \"FREQ=MONTHLY\" or null, \"reminder_min_before\": int or null}. "
    "The title keeps the user's language and drops the date/time/list/label/priority words. "
    "Dates are relative to NOW (given, with its weekday). '#word' is a list if it is in LISTS, "
    "else a label; '@word' is a label. '!alta'/'!high'/'!!!' = 3, '!media' = 2, '!bassa' = 1. "
    "'ogni mese'/'every month' = FREQ=MONTHLY; 'ogni lunedì' = FREQ=WEEKLY;BYDAY=MO. "
    "Never invent a date the text does not imply.")


def _extract(content: str) -> Dict[str, Any]:
    s = (content or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        raise ApiError(502, "tasks.parse_failed", "the assistant did not return a task")
    try:
        d = json.loads(m.group(0))
    except ValueError:
        raise ApiError(502, "tasks.parse_failed", "the assistant did not return valid JSON")
    if not isinstance(d, dict):
        raise ApiError(502, "tasks.parse_failed", "the assistant did not return a task")
    return d


async def parse(text: str, *, lang: Optional[str] = None, now: Optional[str] = None,
                lists: Optional[List[str]] = None, labels: Optional[List[str]] = None) -> Dict[str, Any]:
    lang = lang or default_lang()
    tz = home_tz()
    try:
        ref = datetime.fromisoformat(str(now).replace("Z", "+00:00")) if now else datetime.now(tz)
    except ValueError:
        ref = datetime.now(tz)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=tz)
    lists = lists or []
    user = (f"NOW: {ref.strftime('%A %Y-%m-%d %H:%M')} ({ref.tzinfo})\nLANG: {lang}\n"
            f"LISTS: {json.dumps(lists, ensure_ascii=False)}\n"
            f"LABELS: {json.dumps(labels or [], ensure_ascii=False)}\nTEXT: {text}")
    res = await llm.chat([{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}],
                         None, settings().model_default, max_tokens=300, timeout=20)
    d = _extract((res.get("message") or {}).get("content") or "")
    raw: Dict[str, Any] = {"title": str(d.get("title") or text)}
    due = d.get("due")
    if isinstance(due, str) and due.strip():
        raw["due"] = due.strip()
    if isinstance(d.get("priority"), int) and d["priority"] in (0, 1, 2, 3):
        raw["priority"] = d["priority"]
    if isinstance(d.get("labels"), list):
        raw["labels"] = [x for x in d["labels"] if isinstance(x, str)][:20]
    if isinstance(d.get("rrule"), str) and d["rrule"].strip():
        raw["rrule"] = d["rrule"]
    mins = d.get("reminder_min_before")
    if isinstance(mins, int) and not isinstance(mins, bool) and 0 <= mins <= 60 * 24 * 30:
        raw["reminders"] = [{"before_min": mins}]
    try:
        ch = clean_changes(raw, tz, create=True)
    except ApiError:
        # one bad field must not lose the rest: retry without the risky ones
        for k in ("rrule", "due", "reminders"):
            raw.pop(k, None)
        ch = clean_changes(raw, tz, create=True)
    known = {fold(x): x for x in lists}
    lst = d.get("list")
    out: Dict[str, Any] = {
        "title": ch["title"], "due": ch.get("due"), "priority": ch.get("priority", 0),
        "labels": ch.get("labels", []), "rrule": ch.get("rrule"),
        "reminders": [r.to_json() for r in ch.get("reminders", [])],
        "list": known.get(fold(lst)) if isinstance(lst, str) else None, "source": "llm"}
    return out
