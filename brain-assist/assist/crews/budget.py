# SPDX-License-Identifier: MPL-2.0
"""Cost control of a scheduled crew run (design 2026-12-11 unified schedules, phase 7).

A schedule may carry a `budget`: `{max_steps, token_cap}`, every key optional, an absent
budget means the server's own caps and nothing here changes. The run time is already capped by the schedule's own `max_runtime_s`. A crew run was the one executor that recorded no tokens and
no steps and had no cap of its own: this meters it member by member and stops it before the next member starts once a
cap is reached. A stop is a clean failure of the run (`crews.budget_exceeded`) with the tokens and steps spent so far
recorded on the run, never a half-written answer.

The meter reads what each member's sub-turn already measured (`TurnResult.timings["llm"]`); it adds no model call. Members
that run in parallel (fan-out) are checked when they start, so a fan-out can overshoot a cap by at most the members already
running. Coding and remote slots add steps but report no tokens (they run elsewhere).

Flag `CREWS_BUDGET_SMART` (default off, nothing above changes without it): the run is refused before it starts when its budget
cannot buy the minimum useful result (`affordable`), a share of the token cap (`CREWS_WRAP_RESERVE_PCT`, 15) is kept for the lead so
that it can still summarise when the budget ends (the run then ends «done» with the stop cause `budget`, not as a failure), a member
is not started when the rest cannot cover its estimated cost, and `step_token_cap` stops the run after a member that used more than
that (it cannot cut a member halfway: the cap acts when the member returns). The totals are in the job's `meta.spend`, so a requeued
job starts from them."""
from __future__ import annotations

import logging
import os
import statistics
from typing import Any, Dict, List, Optional

from ..errors import ApiError

log = logging.getLogger("brain-assist.crews")

# key -> (lowest, highest) accepted
LIMITS = {"max_steps": (1, 200), "token_cap": (1000, 5_000_000), "step_token_cap": (500, 2_000_000)}

# Smarter cost control (flag, default OFF = the behaviour above, unchanged): an estimate before a member starts, a wrap-up reserve
# for the lead and a cap for one member. Without the flag a reached cap is a hard failure of the run, as before.
SMART_ENV = "CREWS_BUDGET_SMART"
CODES = ("crews.budget_exceeded", "crews.budget_unaffordable")


def smart() -> bool:
    return os.getenv(SMART_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _num(name: str, default: float, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(os.getenv(name, default))))
    except ValueError:
        return default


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

    def __init__(self, token_cap: int = 0, max_steps: int = 0, step_token_cap: int = 0):
        self.token_cap, self.max_steps = int(token_cap or 0), int(max_steps or 0)
        self.step_token_cap = int(step_token_cap or 0)
        self.prompt = self.completion = self.steps = 0
        self.ledger: List[Dict[str, Any]] = []
        self.step_over = ""                      # set when one member used more than `step_token_cap` (flag on)

    def snapshot(self) -> Dict[str, Any]:
        """What survives a restart: the totals and the per-member ledger (counts only, never text)."""
        return {"prompt": self.prompt, "completion": self.completion, "steps": self.steps,
                "ledger": self.ledger[-50:], "step_over": self.step_over}

    def restore(self, snap: Any) -> "Meter":
        """Take back the totals of an earlier attempt of the same run (a requeued job). A damaged value is nothing."""
        if not isinstance(snap, dict):
            return self
        try:
            self.prompt, self.completion = max(0, int(snap.get("prompt") or 0)), max(0, int(snap.get("completion") or 0))
            self.steps = max(0, int(snap.get("steps") or 0))
            self.ledger = [e for e in (snap.get("ledger") or []) if isinstance(e, dict)][-50:]
            self.step_over = str(snap.get("step_over") or "")[:200]
        except (TypeError, ValueError):
            self.prompt = self.completion = self.steps = 0
            self.ledger = []
        return self

    def estimate(self) -> int:
        """Tokens one more member will probably need: the median of the members that reported tokens in this run, else a default."""
        seen = [int(e.get("tokens") or 0) for e in self.ledger if int(e.get("tokens") or 0) > 0]
        if seen:
            return int(statistics.median(seen))
        return int(_num("CREWS_EST_MEMBER_TOKENS", 4000, 200, 200_000))

    def reserve(self) -> int:
        """Tokens kept back for the lead's wrap-up (a share of the cap), 0 when the flag is off or there is no token cap."""
        if not smart() or not self.token_cap:
            return 0
        return int(self.token_cap * _num("CREWS_WRAP_RESERVE_PCT", 15, 5, 40) / 100)

    def affordable(self) -> Optional[str]:
        """Before the run starts: why the budget cannot buy the minimum useful result (the first member and the lead), or None."""
        if not smart():
            return None
        need = 2 * self.estimate()
        if self.token_cap and self.token_cap < need:
            return (f"the token budget ({self.token_cap}) cannot cover the minimum useful run "
                    f"(about {need}: one member and the lead's answer)")
        if self.max_steps and self.max_steps < 2:
            return f"the step budget ({self.max_steps}) cannot cover one member and the lead's answer"
        return None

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
        if smart() and self.step_token_cap and p + c > self.step_token_cap and slot != "lead":
            self.step_over = f"member {slot} used {p + c} tokens, over the per-step cap ({self.step_token_cap})"

    def extra(self, slot: str, tokens: int) -> None:
        """Tokens of a helper call that is not a member (the blind verifier): counted against the cap."""
        self.completion += max(0, int(tokens))
        self.ledger.append({"slot": slot, "tokens": int(tokens), "steps": 0})

    def steps_only(self, slot: str, steps: int) -> None:
        """A member that reports no tokens (coding or remote slot)."""
        self.steps += max(0, steps)
        self.ledger.append({"slot": slot, "tokens": 0, "steps": steps})

    def stop_reason(self, lead: bool = False) -> Optional[str]:
        if smart():
            if lead:
                return None                       # the lead always gets to summarise: that is what the reserve is for
            if self.step_over:
                return self.step_over
            if self.token_cap:
                left = self.token_cap - self.reserve() - self.tokens
                if left <= 0:
                    return f"the token budget of this job ({self.token_cap}) is used up (the rest is kept for the lead's summary)"
                if left < self.estimate():
                    return (f"the token budget left ({left}) cannot cover the next member (about {self.estimate()}); "
                            "the rest is kept for the lead's summary")
            if self.max_steps and self.steps >= max(1, self.max_steps - 1):
                return f"the step budget of this job ({self.max_steps}) is used up (one step is kept for the lead's summary)"
            return None
        if self.token_cap and self.tokens >= self.token_cap:
            return f"the token budget of this job ({self.token_cap}) is used up"
        if self.max_steps and self.steps >= self.max_steps:
            return f"the step budget of this job ({self.max_steps}) is used up"
        return None

    def check(self, lead: bool = False) -> None:
        why = self.stop_reason(lead)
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
