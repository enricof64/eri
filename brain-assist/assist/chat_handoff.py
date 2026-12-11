# SPDX-License-Identifier: AGPL-3.0-only
"""«Continue in Chat» from the pill (SPEC §893).

The pill (client `assist`) answers in a few words. When the answer is the kind that deserves the full chat
(long, a table, an artifact, a heavy tool run, an in-depth question) the reply carries a `handoff` object and
ONE short extra sentence, appended to the visible reply by the server on the wire. It is never injected in the
system prompt or the user message (the cacheable prefix stays byte-identical) and never stored: the stored
answer is the model's own, so Chat shows it without the line.

No imports from the rest of the package except `lang`/`server_texts` (function-local).
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, Iterable, Optional

#: only the pill speaks the hint: it is the one client with a one-line answer and a side button
PILL_CLIENT = "assist"

_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$", re.M)


def _int(raw: str, default: int) -> int:
    try:
        return int(raw.strip() or default)
    except ValueError:
        return default


def enabled() -> bool:
    """`PILL_HANDOFF_HINT` (default on): `0` removes the hint line; the `handoff` object is still sent."""
    return os.getenv("PILL_HANDOFF_HINT", "1").strip().lower() not in ("0", "false", "no", "off")


def min_answer_chars() -> int:
    return _int(os.getenv("PILL_HANDOFF_MIN_ANSWER_CHARS", "500"), 500)


def min_question_chars() -> int:
    return _int(os.getenv("PILL_HANDOFF_MIN_QUESTION_CHARS", "280"), 280)


def min_tool_calls() -> int:
    return _int(os.getenv("PILL_HANDOFF_MIN_TOOL_CALLS", "4"), 4)


def has_table(text: str) -> bool:
    """A Markdown table: a separator row (`|---|---|`)."""
    return bool(_TABLE_SEP.search(text or ""))


def tool_calls(steps: Optional[Iterable[Dict[str, Any]]]) -> int:
    return sum(1 for s in (steps or ()) if isinstance(s, dict) and s.get("kind") == "tool")


def reasons(answer: str, question: str = "", artifacts: Any = None, steps: Any = None) -> list:
    """Why this answer deserves the chat. Empty = it does not. Documented heuristic (SPEC §893.2):

    - `artifact`: the turn wrote an artifact;
    - `table`: the answer contains a Markdown table;
    - `long`: the answer is at least `PILL_HANDOFF_MIN_ANSWER_CHARS` characters;
    - `tools`: the turn ran at least `PILL_HANDOFF_MIN_TOOL_CALLS` tools (the explicit tool signal);
    - `deep`: the question itself is at least `PILL_HANDOFF_MIN_QUESTION_CHARS` characters.
    """
    out = []
    if artifacts:
        out.append("artifact")
    if has_table(answer):
        out.append("table")
    if len((answer or "").strip()) >= min_answer_chars():
        out.append("long")
    n = min_tool_calls()
    if n > 0 and tool_calls(steps) >= n:
        out.append("tools")
    if len((question or "").strip()) >= min_question_chars():
        out.append("deep")
    return out


def build(conversation_id: Optional[str], answer: str, question: str = "", artifacts: Any = None,
          steps: Any = None) -> Optional[Dict[str, Any]]:
    """The `handoff` object of a pill answer, or None when the turn left no conversation to continue
    (a temporary chat, an error). `link` is the deep link Chat opens (`brain://chat/<id>`)."""
    if not conversation_id:
        return None
    why = reasons(answer, question, artifacts, steps)
    return {"conversation_id": conversation_id, "link": f"brain://chat/{conversation_id}",
            "suggest": bool(why), "reasons": why}


def hint(person: Any = None) -> str:
    """The one-line suggestion, in the person's language (never hard-coded Italian)."""
    from . import server_texts
    from .lang import person_language
    return server_texts.t("pill_handoff_hint", person_language(person))
