# SPDX-License-Identifier: MPL-2.0
"""Tool-output archive by id, phase 1 (SPEC §927.7): counters only.

`TOOL_ARCHIVE=shadow` measures, for each turn, how many tool results the loop carries, how many characters and
(estimated) tokens they take against the whole prompt, and how heavy they are at every step. Numbers only: no result text,
no tool arguments, no user id ever reaches a counter, a log line or a trace field, and nothing changes in the prompt.
`off` (the default) builds no object and writes nothing. Phase 2 (the archive itself) is not here.
"""
from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Sequence

from . import context as budget

log = logging.getLogger("brain-assist.tool_archive")

MAX_STEP_ROWS = 24
#: a step whose tool results are at least this share of the estimated prompt is «heavy»
SHARES = (0.25, 0.5, 0.75)


def mode() -> str:
    v = (os.getenv("TOOL_ARCHIVE", "off") or "off").strip().lower()
    return v if v in ("shadow", "on") else "off"


def shadow_enabled() -> bool:
    """Only `shadow` counts; `on` belongs to phase 2 and does nothing here."""
    return mode() == "shadow"


class Counters:
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.c: Dict[str, int] = {
            "turns": 0, "turns_with_tool_results": 0, "steps": 0, "steps_with_tool_results": 0,
            "tool_results": 0, "tool_chars": 0, "tool_tokens_est": 0, "prompt_tokens_est_at_steps": 0,
            "steps_share_ge_25": 0, "steps_share_ge_50": 0, "steps_share_ge_75": 0,
            "turns_peak_ge_25": 0, "turns_peak_ge_50": 0, "turns_peak_ge_75": 0}

    def snapshot(self) -> Dict[str, int]:
        return dict(self.c)


COUNTERS = Counters()


class Shadow:
    """One turn. `observe` is called once per LLM step with the messages that step sent."""

    def __init__(self) -> None:
        self.steps = 0
        self.seen = 0               # tool results already counted as «new»
        self.chars_seen = 0
        self.peak = 0.0
        self.peak_marks = 0         # how many of SHARES the peak has already crossed (counted once per turn)
        self.rows: List[Dict[str, Any]] = []

    def observe(self, step: int, messages: Sequence[Dict[str, Any]], tools: Optional[Sequence[dict]],
                prompt_tokens: Any = None) -> Dict[str, Any]:
        c = COUNTERS.c
        n = chars = toks = 0
        for m in messages:
            if m.get("role") == "tool":
                s = m.get("content")
                s = s if isinstance(s, str) else ""
                n += 1
                chars += len(s)
                toks += budget.text_tokens(s)
        total = max(1, budget.estimate(messages, tools))
        share = toks / total
        if self.steps == 0:
            c["turns"] += 1
        self.steps += 1
        c["steps"] += 1
        c["prompt_tokens_est_at_steps"] += total
        if n:
            if self.seen == 0:
                c["turns_with_tool_results"] += 1
            c["steps_with_tool_results"] += 1
            c["tool_results"] += max(0, n - self.seen)
            c["tool_chars"] += max(0, chars - self.chars_seen)
            c["tool_tokens_est"] += toks
            self.seen, self.chars_seen = max(self.seen, n), max(self.chars_seen, chars)
            for mark, key in zip(SHARES, ("25", "50", "75")):
                if share >= mark:
                    c["steps_share_ge_" + key] += 1
            crossed = sum(1 for mark in SHARES if share >= mark)
            for i in range(self.peak_marks, crossed):
                c["turns_peak_ge_" + ("25", "50", "75")[i]] += 1
            self.peak_marks = max(self.peak_marks, crossed)
            self.peak = max(self.peak, share)
        try:
            pt = int(prompt_tokens) if prompt_tokens is not None else None
        except (TypeError, ValueError):
            pt = None
        row = {"step": step, "tool_results": n, "tool_chars": chars, "tool_tokens_est": toks,
               "prompt_tokens_est": total, "share": round(share, 3)}
        if pt:
            row["prompt_tokens"] = pt
        if len(self.rows) < MAX_STEP_ROWS:
            self.rows.append(row)
        return row

    def summary(self) -> Dict[str, Any]:
        return {"mode": "shadow", "steps": self.steps, "tool_results": self.seen, "tool_chars": self.chars_seen,
                "peak_share": round(self.peak, 3), "per_step": list(self.rows)}

    def finish(self) -> None:
        if self.seen:
            log.info("tool archive shadow: %d tool results, %d chars, peak share %.0f%% of the estimated prompt over %d steps",
                     self.seen, self.chars_seen, self.peak * 100, self.steps)


def new_shadow() -> Optional[Shadow]:
    return Shadow() if shadow_enabled() else None


def observe(sh: Optional[Shadow], timings: Dict[str, Any], step: int, messages: Sequence[Dict[str, Any]],
            tools: Optional[Sequence[dict]], prompt_tokens: Any = None) -> None:
    """Best effort: a failure here never touches a turn."""
    if sh is None:
        return
    try:
        sh.observe(step, messages, tools, prompt_tokens)
        timings["tool_archive_shadow"] = sh.summary()
    except Exception:  # noqa: BLE001
        log.debug("tool archive shadow failed", exc_info=True)


def finish(sh: Optional[Shadow]) -> None:
    if sh is None:
        return
    try:
        sh.finish()
    except Exception:  # noqa: BLE001
        log.debug("tool archive shadow finish failed", exc_info=True)


def metrics() -> List[tuple]:
    """Prometheus samples for `/metrics`, only while `TOOL_ARCHIVE=shadow`."""
    if not shadow_enabled():
        return []
    return [("assist_tool_archive_shadow_total", "counter",
             "TOOL_ARCHIVE=shadow counters: turns, tool results, chars, estimated tokens, heavy steps/turns (numbers only)",
             [({"name": k}, v) for k, v in sorted(COUNTERS.snapshot().items())])]
