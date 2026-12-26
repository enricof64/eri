# SPDX-License-Identifier: MPL-2.0
"""What a side activity sets aside and what it can pass on (docs/dev/eri-finance-cashflow.md 23.3, 23.5, 23.6; CF14c): its own reserves, its forecast pool and the per-role report.
Pure: no I/O, no clock, integer cents, deterministic. It reads the activity's ledger (`cashflow_activity.ledger`) and the pool's cash; it NEVER feeds the personal spendable amount
(23.2) and moves no money: the sweep is a suggestion the person acts on at the bank (or with the existing `activity_sweep_cents` setting).

Reserves. An annual or irregular cost of the activity (property tax, insurance, a repair) is a `cost` category that shows up in fewer than `LUMPY_MONTHS` of the last twelve months;
its reserve is the twelve-month total over twelve, half up, per month. A category that recurs most months is a regular cost, already inside the month's net, and gets no reserve. The
tax reserve is the interim one of the ledger (never a tax calculation).
Forecast. The twelve-month averages carried forward: income, regular costs, lumpy costs (smoothed), the tax set-aside; the pool's cash grows by the net and the money held for the tax
and the reserves is shown apart, so `free` is what the activity could pass on. A pool with less than three months of history says so."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

LUMPY_MONTHS = 6
WINDOW = 12
MIN_HISTORY = 3


def _div_round(a: int, n: int) -> int:
    return (a + n // 2) // n if a >= 0 else -((-a + n // 2) // n)


def _months_back(end: date, n: int) -> List[str]:
    y, m = end.year, end.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return sorted(out)


def _tax_per_month(method: str, rate_bp: int, amount_cents: int, net: int) -> Optional[int]:
    if method == "percent_of_net":
        return (max(0, net) * rate_bp + 5000) // 10000
    if method == "fixed_per_period":
        return amount_cents
    if method == "none":
        return 0
    return None


def reserves(ledger: Mapping[str, Any], today: date, tax: Mapping[str, Any]) -> Dict[str, Any]:
    """The activity's own reserves from its ledger of the last twelve months ending at `today`'s month (`ledger["months"]` rows with `by_category`)."""
    window = _months_back(today, WINDOW)
    rows = {m["month"]: m for m in ledger.get("months", ()) if m["month"] in window}
    cats: Dict[str, Dict[str, Any]] = {}
    for m in rows.values():
        for c in m.get("by_category", ()):
            if c["kind"] != "cost":
                continue
            e = cats.setdefault(c["key"], {"total": 0, "months": 0})
            e["total"] += c["cents"]
            e["months"] += 1 if c["cents"] > 0 else 0
    out: List[Dict[str, Any]] = []
    for key in sorted(cats):
        e = cats[key]
        lumpy = 0 < e["months"] < LUMPY_MONTHS
        out.append({"key": key, "total_cents": e["total"], "months_with_cost": e["months"], "lumpy": lumpy, "per_month_cents": _div_round(e["total"], WINDOW) if lumpy and e["total"] > 0 else 0})
    ytd = [m for k, m in sorted(rows.items()) if k[:4] == f"{today.year:04d}"]
    known = tax.get("method") != "computed"
    return {"window_months": WINDOW, "categories": out, "set_aside_per_month_cents": sum(c["per_month_cents"] for c in out),
            "tax": {"method": tax.get("method", "none"), "ytd_cents": sum(m["tax_reserve_cents"] or 0 for m in ytd) if known else None},
            "history_months": len(rows)}


def forecast(ledger: Mapping[str, Any], today: date, tax: Mapping[str, Any], cash_cents: Optional[int], months: int = 12) -> Dict[str, Any]:
    """The activity pool over the next `months`: net from the twelve-month averages, the tax set-aside, the reserves held and what is free. `cash_cents` is the booked balance of
    the activity's accounts (None: unknown, the series then shows only the flows)."""
    if not 1 <= months <= 24:
        raise ValueError("months is 1 to 24")
    res = reserves(ledger, today, tax)
    window = set(_months_back(today, WINDOW))
    rows = [m for m in ledger.get("months", ()) if m["month"] in window]
    income = sum(m["income_cents"] for m in rows)
    cost = sum(m["cost_cents"] for m in rows)
    avg_income, avg_net = _div_round(income, WINDOW), _div_round(income - cost, WINDOW)
    tax_m = _tax_per_month(tax.get("method", "none"), int(tax.get("rate_bp", 0)), int(tax.get("amount_cents", 0)), avg_net)
    notes: List[str] = []
    if res["history_months"] < MIN_HISTORY:
        notes.append("less than three months of this activity's movements: the averages are rough")
    if tax_m is None:
        notes.append("the tax reserve is computed by the tax module, which is not available yet: no figure is given")
    if cash_cents is None:
        notes.append("the balance of the activity's accounts is unknown: only the flows are shown")
    held0 = res["tax"]["ytd_cents"] or 0
    series: List[Dict[str, Any]] = []
    y, m = today.year, today.month
    cash, held = cash_cents, held0
    for i in range(1, months + 1):
        m += 1
        if m == 13:
            y, m = y + 1, 1
        if m == 1:
            held = 0                                                       # a new tax year: last year's reserve has been paid out
        held += tax_m or 0
        cash = None if cash is None else cash + avg_net
        series.append({"month": f"{y:04d}-{m:02d}", "net_cents": avg_net, "tax_reserve_cents": tax_m, "cash_cents": cash, "held_cents": held,
                       "free_cents": None if cash is None else cash - held})
    after_tax = avg_net - (tax_m or 0)
    return {"basis_months": res["history_months"], "avg_income_cents": avg_income, "avg_net_cents": avg_net, "tax_per_month_cents": tax_m,
            "reserves_per_month_cents": res["set_aside_per_month_cents"], "sweepable_per_month_cents": max(0, after_tax), "months": series, "notes": notes}


ROLE_ORDER = ("income", "spending", "shared_household", "side_activity", "savings", "other")


def role_report(roles: Iterable[Sequence[Any]], txs: Iterable[Any], month: str) -> Dict[str, Any]:
    """Per role, for one calendar month (`YYYY-MM`): money in, money out, net and the movements of the accounts that carry the role. `roles` are (account, role) pairs; an account with
    several roles is counted under each (said in `notes`: the roles are not added together). Own transfers (and paired ones) are shown apart as `transfers_cents`, never as in or out;
    pending movements are left out. Money in whole cents."""
    by: Dict[str, List[str]] = {}
    for acct, role in roles:
        by.setdefault(role, [])
        if acct not in by[role]:
            by[role].append(acct)
    multi = {a for a in {a for v in by.values() for a in v} if sum(1 for v in by.values() if a in v) > 1}
    rows = []
    for role in sorted(by, key=lambda r: ROLE_ORDER.index(r) if r in ROLE_ORDER else 99):
        ids = set(by[role])
        i = o = t = n = 0
        for x in txs:
            if x.account not in ids or x.pending or f"{x.day.year:04d}-{x.day.month:02d}" != month:
                continue
            if x.tipo == "trasferimento":
                t += abs(x.cents)
                continue
            n += 1
            if x.cents > 0:
                i += x.cents
            else:
                o += -x.cents
        rows.append({"role": role, "accounts": len(ids), "in_cents": i, "out_cents": o, "net_cents": i - o, "transfers_cents": t, "movements": n})
    notes = ["an account with several roles is counted under each of them: do not add the roles together"] if multi else []
    return {"month": month, "roles": rows, "notes": notes}
