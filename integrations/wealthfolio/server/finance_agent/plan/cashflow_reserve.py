# SPDX-License-Identifier: MPL-2.0
"""The reserve plan (docs/dev/eri-finance-cashflow.md 6, 10.4, slice CF4): the Python reference of the `cf_reserve_plan` op of `eri-finance-match`
(`reserve.rs`), held to it by `shared/finance-match-golden` (kind `reserve_plan`). Pure: no I/O, no clock, integer cents only, deterministic.

A dated reserve with planned amount `A`, due date `d` and funded earmark `F` needs `max(0, A - F)`. It is set aside on the paydays from today up to
and including the last one BEFORE `d` (at least one), by largest remainder: with `n` paydays every one gets `need // n` and the first `need % n` one
cent more, so the schedule sums to the need to the cent. `per_month` is `ceil(need / months_left)`, `accrued_target` after a payday is `min(F, A)` plus
what was set aside up to it. `catch_up` is a due date nearer than `min_runway_periods` paydays: the whole need is still spread to the due date, never
past it, and the reserve is `behind`. A reserve with nothing left to fund is `ahead`. Virtual funding has no history, so `behind` is a statement about the
runway, not about missed set-asides.

An irregular bucket has no date: `per_month = ceil(annualised / 12)`. Their total never exceeds `irregular_cap_bp` of the person's average monthly
discretionary spend: while it does, the largest (per month, then id) is `not reserved: over_cap`. No discretionary figure means no cap is applied.
The answer is an estimate: the planned amounts and the paydays are projections the caller supplies."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

DEFAULT_RUNWAY = 3
DEFAULT_CAP_BP = 1500
MAX_ITEMS = 2000
MAX_PAYDAYS = 400


def _cdiv(a: int, b: int) -> int:
    return -(-a // b)


def _int(v: Any, what: str, lo: int = 0, hi: int = 10 ** 12) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError(f"{what} is a whole number from {lo} to {hi}")
    return v


def months_left(today: date, due: date) -> int:
    """Whole calendar months from today to the due date, at least 1."""
    m = (due.year - today.year) * 12 + due.month - today.month - (1 if due.day < today.day else 0)
    return max(1, m)


def clean(params: Mapping[str, Any]) -> Dict[str, Any]:
    p = dict(params or {})
    pd = []
    for x in p.get("paydays") or ():
        try:
            pd.append(date.fromisoformat(x))
        except (TypeError, ValueError):
            raise ValueError("paydays are ISO dates") from None
    if len(pd) > MAX_PAYDAYS or any(b <= a for a, b in zip(pd, pd[1:])):
        raise ValueError(f"paydays are at most {MAX_PAYDAYS} dates in increasing order")
    runway = _int(p.get("min_runway_periods", DEFAULT_RUNWAY), "min_runway_periods", 1, 24)
    cap_bp = _int(p.get("irregular_cap_bp", DEFAULT_CAP_BP), "irregular_cap_bp", 0, 10000)
    disc = p.get("discretionary_monthly_cents")
    disc = None if disc is None else _int(disc, "discretionary_monthly_cents")
    reserves, buckets, seen = [], [], set()
    for r in p.get("reserves") or ():
        rid = r.get("id")
        if not rid or rid in seen:
            raise ValueError("every reserve and bucket has its own id")
        seen.add(rid)
        try:
            due = date.fromisoformat(r.get("due"))
        except (TypeError, ValueError):
            raise ValueError("a reserve needs an ISO due date") from None
        reserves.append({"id": rid, "planned_cents": _int(r.get("planned_cents"), "planned_cents"), "funded_cents": _int(r.get("funded_cents", 0), "funded_cents"), "due": due})
    for b in p.get("buckets") or ():
        bid = b.get("id")
        if not bid or bid in seen:
            raise ValueError("every reserve and bucket has its own id")
        seen.add(bid)
        buckets.append({"id": bid, "annualised_cents": _int(b.get("annualised_cents"), "annualised_cents")})
    if len(reserves) + len(buckets) > MAX_ITEMS:
        raise ValueError(f"at most {MAX_ITEMS} reserves and buckets")
    return {"paydays": pd, "min_runway_periods": runway, "irregular_cap_bp": cap_bp, "discretionary": disc,
            "reserves": sorted(reserves, key=lambda r: r["id"]), "buckets": sorted(buckets, key=lambda b: b["id"])}


def _plan_one(r: Mapping[str, Any], today: date, paydays: Sequence[date], runway: int) -> Dict[str, Any]:
    a, f, due = r["planned_cents"], r["funded_cents"], r["due"]
    need = max(0, a - f)
    days = [d for d in paydays if today <= d < due]
    n_raw = len(days)
    days = days or [today]
    n = len(days)
    base, rem = divmod(need, n)
    sched = [{"payday": d.isoformat(), "set_aside_cents": base + (1 if i < rem else 0)} for i, d in enumerate(days)]
    acc, cum = [], min(f, a)
    for s in sched:
        cum += s["set_aside_cents"]
        acc.append({"payday": s["payday"], "accrued_target_cents": cum})
    catch = need > 0 and n_raw < runway
    status = "ahead" if need == 0 else ("behind" if catch else "on_track")
    return {"id": r["id"], "planned_cents": a, "funded_cents": f, "need_cents": need, "due": due.isoformat(), "runway_periods": n_raw, "schedule": sched,
            "accrued_target_by_period": acc, "per_month_cents": _cdiv(need, months_left(today, due)) if need else 0, "catch_up": catch, "status": status}


def reserve_plan(today: date, params: Mapping[str, Any]) -> Dict[str, Any]:
    p = clean(params)
    res = [_plan_one(r, today, p["paydays"], p["min_runway_periods"]) for r in p["reserves"]]
    rows = [{"id": b["id"], "annualised_cents": b["annualised_cents"], "per_month_cents": _cdiv(b["annualised_cents"], 12), "reserved": True, "reason": ""} for b in p["buckets"]]
    total = sum(b["per_month_cents"] for b in rows)
    cap = None if p["discretionary"] is None else p["discretionary"] * p["irregular_cap_bp"] // 10000
    if cap is not None:
        for b in sorted(rows, key=lambda b: (-b["per_month_cents"], b["id"])):
            if total <= cap:
                break
            b["reserved"], b["reason"] = False, "over_cap"
            total -= b["per_month_cents"]
    return {"reserves": res, "buckets": rows,
            "irregular": {"total_cents": total, "uncapped_total_cents": sum(b["per_month_cents"] for b in rows), "cap_cents": cap, "cap_bp": p["irregular_cap_bp"],
                          "discretionary_monthly_cents": p["discretionary"], "cap_applied": cap is not None, "over_cap": any(not b["reserved"] for b in rows)},
            "estimate": True}
