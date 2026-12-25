# SPDX-License-Identifier: MPL-2.0
"""The evaluation gate and the circuit breaker (SPEC §999.7, §999.11): when may a space file by itself, and when does it stop.

GATE. A space may be set to `auto` / `silent` only after it has been in shadow for `FILING_SHADOW_DAYS` (14) AND at least 50 of the person's
answers to cards where the deterministic layers alone would have filed agreed with that choice at 95% or more. The numbers are the cards'
own (`CardStore.shadow`); there is no other way to open it, and `store.gate_passed` is the only question anything asks.

BREAKER. For a space on `auto` / `silent`: the filer's own acts of the last 7 days, of which more than 10% were undone or moved by the person
afterwards (with at least 10 acts) put the space back to `ask`, say so once, and leave an audit line. It never undoes anything.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .cards import CardStore
from .log import DAY, FilingLog

MIN_DECISIONS = 50
MIN_RATE = 0.95
BREAKER_RATE = 0.10
BREAKER_MIN = 10
BREAKER_DAYS = 7


def shadow_days() -> int:
    try:
        return max(0, int(os.getenv("FILING_SHADOW_DAYS", "14") or 14))
    except ValueError:
        return 14


@dataclass
class Gate:
    space: str
    decisions: int
    agreed: int
    days: int
    passed: bool
    why: str                 # why not: needs_decisions | needs_rate | needs_days | "" when passed

    @property
    def rate(self) -> float:
        return self.agreed / self.decisions if self.decisions else 0.0

    def view(self) -> Dict[str, Any]:
        return {"space": self.space, "decisions": self.decisions, "agreed": self.agreed, "rate": round(self.rate, 3), "days": self.days,
                "passed": self.passed, "why": self.why,
                "needs": {"decisions": MIN_DECISIONS, "rate": MIN_RATE, "days": shadow_days()}}


def gate(store: CardStore, person: str, space: str, now: Optional[float] = None) -> Gate:
    t = float(now if now is not None else time.time())
    sh = store.shadow(person, space)
    days = int((t - sh["first"]) // DAY) if sh.get("first") else 0
    n, ok = sh["decisions"], sh["agreed"]
    why = ""
    if n < MIN_DECISIONS:
        why = "needs_decisions"
    elif ok / n < MIN_RATE:
        why = "needs_rate"
    elif days < shadow_days():
        why = "needs_days"
    return Gate(space, n, ok, days, not why, why)


def plain(g: Gate, lang: str = "en") -> str:
    """«su 62 proposte, 60 giuste»: the numbers in words, for the status page."""
    if lang.startswith("it"):
        return f"su {g.decisions} proposte, {g.agreed} giuste"
    return f"of {g.decisions} proposals, {g.agreed} right"


# ── the breaker ─────────────────────────────────────────────────────────────

def tripped(log: FilingLog, person: str, space: str, now: Optional[float] = None) -> Optional[Dict[str, int]]:
    t = float(now if now is not None else time.time())
    st = log.auto_filings(person, space, t - BREAKER_DAYS * DAY)
    if st["filings"] >= BREAKER_MIN and st["bad"] / st["filings"] > BREAKER_RATE:
        return st
    return None


def auto_spaces(settings: Dict[str, Any]) -> List[str]:
    return sorted({k.partition(":")[0] for k, v in (settings.get("modes") or {}).get("by_space_source", {}).items() if v in ("auto", "silent")})
