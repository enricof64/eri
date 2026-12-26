# SPDX-License-Identifier: MPL-2.0
"""The Allocation of the month as the screen reads it (docs/dev/eri-finance-cashflow.md 12, slice CF8): the pool is `spendable_month` of CF5 (one source, never recomputed), the
targets are the envelopes' own `envelope_period.target` of the month (the existing store, no second table), the remainder is shown live and never forced to zero, and a banner offers
the two choices when the targets add up to more than the pool. Pure: the caller hands in the definitions, the overrides, the person's rows and the pool."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Sequence

from . import cashflow_distribute as CD, envelopes as ev
from .types import PlanTx


def flexible_rows(defs: Sequence[ev.EnvDef], overrides: Dict[str, Dict[str, int]], txs: Sequence[PlanTx], month: str, today: date) -> List[Dict[str, Any]]:
    """The active FLEXIBLE envelopes of the month: `{id, name, target_cents, spent_cents, available_cents, median_cents, base_target_cents}`. `median_cents` is the median monthly
    spend of the last three full months (the starting suggestion, 12)."""
    rows = {r.id: r for r in ev.month_view(defs, txs, month, today, overrides)}
    cur = ev.month_key(today)
    months = [ev._shift(cur, -k) for k in (1, 2, 3)]
    out = []
    for d in sorted((d for d in defs if not d.archived and d.kind == "flexible"), key=lambda d: (d.position, d.name, d.id)):
        r = rows.get(d.id)
        if r is None:
            continue
        by = ev.spend_by_month(txs, d.category_ids)
        med = sorted(by.get(m, 0) for m in months)[1]
        out.append({"id": d.id, "name": d.name, "target_cents": r.target, "base_target_cents": d.target_cents, "spent_cents": r.spent, "available_cents": r.available, "median_cents": med})
    return out


def view(rows: Sequence[Dict[str, Any]], month: str, pool_cents: Optional[int], current: bool) -> Dict[str, Any]:
    """The answer of `GET /cashflow/allocation`. Without a pool (another month, or the spendable cannot be computed) the targets are shown and nothing is compared."""
    held = sum(r["target_cents"] for r in rows)
    out: Dict[str, Any] = {"month": month, "current": current, "pool_cents": pool_cents, "allocated_cents": held,
                           "flexible": [{k: r[k] for k in ("id", "name", "target_cents", "spent_cents", "available_cents")} | {"suggested_cents": None} for r in rows],
                           "remainder_cents": None, "unassigned_cents": None, "over_cents": 0, "banner": None, "suggestion": None}
    if pool_cents is None:
        return out
    out["remainder_cents"] = pool_cents - held
    out["unassigned_cents"] = max(0, pool_cents - held)
    sug = CD.suggest_split(pool_cents, [{"id": r["id"], "median_cents": r["median_cents"]} for r in rows])
    got = {r["id"]: r["suggested_cents"] for r in sug["rows"]}
    for f in out["flexible"]:
        f["suggested_cents"] = got[f["id"]]
    out["suggestion"] = {"scaled": sug["scaled"], "total_cents": sug["total_cents"], "applied": False}
    red = CD.reduce_proportionally(pool_cents, [{"id": r["id"], "target_cents": r["target_cents"], "spent_cents": r["spent_cents"]} for r in rows])
    out["over_cents"] = red["over_cents"]
    if red["over_cents"] > 0:
        out["banner"] = {"text": f"your allocation is {red['over_cents'] / 100:,.2f} above your spendable month", "over_cents": red["over_cents"],
                         "choices": [{"kind": "reduce_proportionally", "operation": "allocation_reduce", "fits": red["fits"], "unfit_cents": red["unfit_cents"],
                                      "preview": [{"id": r["id"], "target_cents": r["target_cents"], "new_cents": r["new_cents"]} for r in red["rows"] if r["cut_cents"]]},
                                     {"kind": "edit_by_hand", "operation": "allocation_set"}]}
    return out
