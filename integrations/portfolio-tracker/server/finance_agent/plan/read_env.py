# SPDX-License-Identifier: MPL-2.0
"""Builders of the budget-status read (SPEC 943.10 `native_budget_status`) and of the contract's `Envelope` list. Money leaves here as
decimal numbers in the base currency (cents / 100), every answer with its basis."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from ..view.contract import Envelope
from . import envelopes as ev
from .types import PlanTx


def _m(c: Optional[int]) -> Optional[float]:
    return None if c is None else round(c / 100, 2)


def to_contract(rows: Sequence[ev.EnvMonth]) -> List[Envelope]:
    return [Envelope(id=r.id, name=r.name, kind=r.kind if r.kind in ("fixed", "flexible", "system") else "flexible",
                     target=_m(r.target), carried_in=_m(r.carried_in), spent=_m(r.spent), available=_m(r.available), pace=r.pace,
                     projected=_m(r.projected), rollover=r.rollover, category_ids=list(r.category_ids)) for r in rows]


def status(defs: Sequence[ev.EnvDef], overrides: Dict[str, Dict[str, int]], txs: Sequence[PlanTx], month: str, today: date,
           envelope: str = "") -> Dict[str, Any]:
    rows = ev.month_view(defs, txs, month, today, overrides)
    if envelope:
        rows = [r for r in rows if r.name.lower() == envelope.lower() or r.id == envelope]
    sug = ev.suggest_limits(txs, today, defs)
    return {"month": month, "envelopes": [{**to_contract([r])[0].model_dump(), "remaining_ratio": r.remaining_ratio} for r in rows],
            "suggested": [{"category": s["category"], "suggested": _m(s["suggested"]), "current": _m(s["current"])} for s in sug],
            "basis": ["spent = net outflows of the limit's categories (refunds reduce it); linked transfers between own accounts excluded",
                      "available = target + carried in - spent; pace = share of the limit spent minus share of the month elapsed",
                      "projected = spent + median daily spend of the last three full months x days left",
                      "suggested limits use the last three FULL months, never the partial one", "Budget: ERI plan"]}
