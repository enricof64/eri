# SPDX-License-Identifier: MPL-2.0
"""Distributing the spendable month (docs/dev/eri-finance-cashflow.md 12, 10.1, slice CF8): the arithmetic of the Allocation, pure and in integer cents. Python on purpose (10.1): sums
and ONE deterministic proportional reduction, held to the golden kind `cf_distribute` of `shared/finance-match-golden` (the Python reference IS the implementation; the Rust crates
do not read this kind).

`reduce_proportionally`: when the targets of the flexible envelopes add up to more than the pool, take the excess from them in proportion to what each can still give: the part of its
target above what is already spent this month (a target never goes below what is spent). The shares are exact to the cent by the largest-remainder rule (ties to the smaller id), no
envelope gives more than it can, and when even the floors do not fit the answer says by how much (`unfit_cents`) instead of pretending. Nothing here touches a reserve, a fixed bill, a goal
or a debt: they are already deducted from the pool, so they are not envelopes the person can take from.

`suggest_split`: the starting split, the median monthly spend of each envelope; scaled DOWN to the pool (largest remainder) when it would not fit, left as it is when it does."""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

MAX_ROWS = 200
MAX_CENTS = 10 ** 12


def _int(v: Any, what: str, lo: int = 0, hi: int = MAX_CENTS) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} is a whole number of cents from {lo} to {hi}")
    return v


def _rows(rows: Sequence[Mapping[str, Any]], keys: Sequence[str]) -> List[Dict[str, Any]]:
    if len(rows) > MAX_ROWS:
        raise ValueError(f"at most {MAX_ROWS} envelopes")
    out, seen = [], set()
    for i, r in enumerate(rows):
        rid = r.get("id")
        if not isinstance(rid, str) or not rid or rid in seen:
            raise ValueError(f"rows[{i}].id: every envelope has its own id")
        seen.add(rid)
        out.append({"id": rid, **{k: _int(r.get(k), f"rows[{i}].{k}") for k in keys}})
    return out


def _largest_remainder(total: int, weights: Mapping[str, int]) -> Dict[str, int]:
    """`total` cents shared by `weights` (non-negative integers), exact, the leftover cents to the largest fractional parts, ties to the smaller id. All zero weights: all zero."""
    s = sum(weights.values())
    if s == 0 or total == 0:
        return {k: 0 for k in weights}
    base = {k: total * w // s for k, w in weights.items()}
    frac = {k: total * w % s for k, w in weights.items()}
    left = total - sum(base.values())
    for k in sorted((k for k in weights if frac[k] > 0), key=lambda k: (-frac[k], k))[:left]:
        base[k] += 1
    return base


def reduce_proportionally(pool_cents: int, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """`rows`: `{id, target_cents, spent_cents}` of the FLEXIBLE envelopes. Returns `{pool_cents, allocated_cents, over_cents, cut_cents, unfit_cents, fits, rows}` with, per row,
    `{id, target_cents, floor_cents, cut_cents, new_cents}`. A pool below zero reads as it is: the floors say what cannot be given."""
    pool = _int(pool_cents, "pool_cents", -MAX_CENTS, MAX_CENTS)
    rs = _rows(rows, ("target_cents", "spent_cents"))
    total = sum(r["target_cents"] for r in rs)
    over = max(0, total - pool)
    floor = {r["id"]: min(r["target_cents"], r["spent_cents"]) for r in rs}
    room = {r["id"]: r["target_cents"] - floor[r["id"]] for r in rs}
    give = min(over, sum(room.values()))
    cut = _largest_remainder(give, room)
    out = [{"id": r["id"], "target_cents": r["target_cents"], "floor_cents": floor[r["id"]], "cut_cents": cut[r["id"]], "new_cents": r["target_cents"] - cut[r["id"]]} for r in rs]
    return {"pool_cents": pool, "allocated_cents": total, "over_cents": over, "cut_cents": give, "unfit_cents": over - give, "fits": over == give, "rows": out}


def suggest_split(pool_cents: int, rows: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """`rows`: `{id, median_cents}`. The suggestion per envelope, scaled down to the pool when the medians add up to more than it (a pool at or below zero suggests nothing)."""
    pool = _int(pool_cents, "pool_cents", -MAX_CENTS, MAX_CENTS)
    rs = _rows(rows, ("median_cents",))
    total = sum(r["median_cents"] for r in rs)
    if total <= max(pool, 0):
        return {"scaled": False, "total_cents": total, "rows": [{"id": r["id"], "suggested_cents": r["median_cents"]} for r in rs]}
    got = _largest_remainder(max(pool, 0), {r["id"]: r["median_cents"] for r in rs})
    return {"scaled": True, "total_cents": max(pool, 0), "rows": [{"id": r["id"], "suggested_cents": got[r["id"]]} for r in rs]}
