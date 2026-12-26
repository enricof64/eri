# SPDX-License-Identifier: MPL-2.0
"""Read-side builders of slice B3: the person's rules and the open suggestions, as plain dicts (SPEC 943.6, 943.10)."""
from __future__ import annotations

from typing import Any, Dict, List, Sequence

from . import rules as R
from .store_rules import RuleStore
from .types import PlanTx


async def rules_view(store: RuleStore, person: str, txs: Sequence[PlanTx] = ()) -> Dict[str, Any]:
    rs = await store.rules(person)
    own = await store.overrides(person)
    out: List[Dict[str, Any]] = []
    for r in R.ordered(rs) + [x for x in rs if not x.enabled]:
        out.append({"id": r.id, "category": r.category, "conditions": r.conditions, "priority": r.priority, "origin": r.origin,
                    "mode": r.mode, "enabled": r.enabled, "hits": r.hits, "last_hit": r.last_hit or None,
                    "matches_now": sum(1 for t in txs if R.matches(r, t))})
    uncat = sum(1 for t in txs if R.categorise(t, rs, own).source == "none" and not t.category)
    return {"rules": out, "own_categories": len(own), "uncategorised": uncat,
            "basis": "Order: your own category on a movement, then your rules, then learned rules, then the merchant's category. "
                     "A suggestion from the model is never applied until you accept it."}


async def suggestions_view(store: RuleStore, person: str, state: str = "open") -> Dict[str, Any]:
    rows = await store.suggestions(person, state)
    return {"suggestions": [{"tx_id": r["tx_id"], "merchant": r["key"], "category": r["category"], "confidence": r["confidence"],
                             "rationale": r["rationale"]} for r in rows],
            "basis": "Suggested by the local model from the merchant name, the direction and an amount band only. Nothing is applied until you accept."}
