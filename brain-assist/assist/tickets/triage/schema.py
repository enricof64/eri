# SPDX-License-Identifier: MPL-2.0
"""The structured result of a reproduction (SPEC §1002.3). Anything outside it is dropped."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, List, Optional

VERDICTS = ("reproduced", "not_reproduced", "need_info", "not_a_bug", "duplicate_candidate", "unsafe")
QUESTION_IDS = ("version", "steps", "expected_actual", "logs", "environment")
MAX_QUESTIONS = 5
MAX_LOG = 2000


@dataclass(frozen=True)
class Result:
    verdict: str
    summary: str = ""
    questions: List[str] = field(default_factory=list)
    log_excerpt: str = ""


def parse(raw: Any) -> Optional[Result]:
    """A dict or JSON text → Result, or None (not parseable, unknown verdict). Unknown keys and question ids are dropped."""
    if isinstance(raw, (str, bytes)):
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        try:
            raw = json.loads(m.group(0))
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    v = str(raw.get("verdict") or "").strip().lower()
    if v not in VERDICTS:
        return None
    qs: List[str] = []
    for q in raw.get("questions") or []:
        if isinstance(q, str) and q in QUESTION_IDS and q not in qs:
            qs.append(q)
    s = raw.get("summary")
    log = raw.get("log_excerpt")
    return Result(v, " ".join(str(s).split()) if isinstance(s, str) else "", qs[:MAX_QUESTIONS],
                  str(log)[:MAX_LOG] if isinstance(log, str) else "")
