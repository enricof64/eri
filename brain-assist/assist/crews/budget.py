# SPDX-License-Identifier: MPL-2.0
"""Cost control of a scheduled crew run (design 2026-12-11 unified schedules, phase 7).

A schedule may carry a `budget`: `{max_steps, token_cap}`, every key optional, an absent
budget means the server's own caps and nothing here changes. The run time is already capped by the schedule's own `max_runtime_s`. A crew run was the one executor that recorded no tokens and
no steps and had no cap of its own: this meters it member by member and stops it before the next member starts once a
cap is reached. A stop is a clean failure of the run (`crews.budget_exceeded`) with the tokens and steps spent so far
recorded on the run, never a half-written answer.

The meter reads what each member's sub-turn already measured (`TurnResult.timings["llm"]`); it adds no model call. Members
that run in parallel (fan-out) are checked when they start, so a fan-out can overshoot a cap by at most the members already
running. Coding and remote slots add steps but report no tokens (they run elsewhere)."""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..errors import ApiError

log = logging.getLogger("brain-assist.crews")

# key -> (lowest, highest) accepted
LIMITS = {"max_steps": (1, 200), "token_cap": (1000, 5_000_000)}


def clean(raw: Any) -> Optional[Dict[str, int]]:
    """The budget as it will be stored, or None (no budget). 422 `schedule.budget` on anything unknown or out of range."""
    if raw is None or raw == {}:
        return None
    if not isinstance(raw, dict):
        raise ApiError(422, "schedule.budget", "budget must be an object")
    out: Dict[str, int] = {}
    for k, v in raw.items():
        if k not in LIMITS:
            raise ApiError(422, "schedule.budget", f"unknown budget key: {str(k)[:40]}")
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
            raise ApiError(422, "schedule.budget", f"{k} must be a whole number")
        lo, hi = LIMITS[k]
        if not lo <= int(v) <= hi:
            raise ApiError(422, "schedule.budget", f"{k} must be between {lo} and {hi}")
        out[k] = int(v)
    return out or None


def of(sch: Dict[str, Any]) -> Dict[str, int]:
    """The stored budget of a schedule row, re-validated (a damaged value is no budget)."""
    try:
        return clean(sch.get("budget")) or {}
    except ApiError:
        return {}


class Meter:
    """Tokens and steps of one crew run, member by member."""

    def __init__(self, token_cap: int = 0, max_steps: int = 0):
        self.token_cap, self.max_steps = int(token_cap or 0), int(max_steps or 0)
        self.prompt = self.completion = self.steps = 0
        self.ledger: List[Dict[str, Any]] = []

    @property
    def tokens(self) -> int:
        return self.prompt + self.completion

    def add(self, slot: str, res: Any, steps: int) -> None:
        p = c = 0
        for e in (getattr(res, "timings", None) or {}).get("llm") or []:
            p += int(e.get("prompt_tokens") or 0)
            c += int(e.get("completion_tokens") or 0)
        self.prompt, self.completion, self.steps = self.prompt + p, self.completion + c, self.steps + max(0, steps)
        self.ledger.append({"slot": slot, "tokens": p + c, "steps": steps})

    def extra(self, slot: str, tokens: int) -> None:
        """Tokens of a helper call that is not a member (the blind verifier): counted against the cap."""
        self.completion += max(0, int(tokens))
        self.ledger.append({"slot": slot, "tokens": int(tokens), "steps": 0})

    def steps_only(self, slot: str, steps: int) -> None:
        """A member that reports no tokens (coding or remote slot)."""
        self.steps += max(0, steps)
        self.ledger.append({"slot": slot, "tokens": 0, "steps": steps})

    def stop_reason(self) -> Optional[str]:
        if self.token_cap and self.tokens >= self.token_cap:
            return f"the token budget of this job ({self.token_cap}) is used up"
        if self.max_steps and self.steps >= self.max_steps:
            return f"the step budget of this job ({self.max_steps}) is used up"
        return None

    def check(self) -> None:
        why = self.stop_reason()
        if why:
            log.info("crew run stopped by its budget: tokens=%d steps=%d", self.tokens, self.steps)
            raise ApiError(409, "crews.budget_exceeded", why + "; the run was stopped before the next member")

    def into(self, usage: Optional[Dict[str, Any]]) -> None:
        """Copy the totals into the schedule run's usage dict (what the runner records on the run)."""
        if usage is None:
            return
        usage["prompt_tokens"] = int(usage.get("prompt_tokens", 0)) + self.prompt
        usage["completion_tokens"] = int(usage.get("completion_tokens", 0)) + self.completion
        usage["steps"] = self.steps
        usage["crew"] = True
