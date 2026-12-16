# SPDX-License-Identifier: MPL-2.0
"""B3/B4 effect on the reports (SPEC 943.6.2): the person's own category, then their rules, then a merchant definition's category, are
applied to the bank-feed rows every aggregate reads. Transfers are decided BEFORE categories (a linked movement keeps its transfer tag).
An overlay: with the feature off or no rule, the rows are returned unchanged (identity)."""
from __future__ import annotations

from dataclasses import replace
from typing import Any, List, Sequence

from ..cashflow import Tx
from . import rules as R
from .merchants import alias_matches
from .types import to_plan_txs


async def apply(txs: Sequence[Tx], person: str, rule_store: Any, subs_store: Any = None) -> List[Tx]:
    rules = [r for r in await rule_store.rules(person) if r.enabled]
    own = await rule_store.overrides(person)
    aliases, profiles = [], {}
    if subs_store is not None:
        aliases = [a for a in await subs_store.aliases(person)]
        profiles = {p.id: p for p in await subs_store.profiles(person)}
    if not rules and not own and not any(getattr(profiles.get(a.merchant_id), "category", "") for a in aliases):
        return list(txs)
    ptx = to_plan_txs(txs)
    out: List[Tx] = []
    for t, p in zip(txs, ptx):
        if t.tipo in ("trasferimento", "investimento"):
            out.append(t)
            continue
        prof = next((profiles[a.merchant_id].category for a in aliases if a.merchant_id in profiles and alias_matches(a, p)
                     and profiles[a.merchant_id].category), "")
        r = R.categorise(p, rules, own, (), profile_category=prof)
        out.append(replace(t, categoria=r.category) if r.source not in ("none", "transfer") and r.category else t)
    return out
