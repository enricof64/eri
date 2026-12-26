# SPDX-License-Identifier: MPL-2.0
"""The activity ledger of one side activity (docs/dev/eri-finance-cashflow.md 23, CF14): income, costs, net, the interim tax reserve and capital items, per month and per year.
Pure: no I/O, no clock, integer cents, deterministic, so a test pins every figure.

What belongs to the activity: the movements of the accounts tagged `side_activity` and bound to it (`account_ids`), any movement the person ASSIGNED to it (a cost of the let
property paid from the spending account) and any movement one of its assignment rules matches. A movement assigned by hand to ANOTHER activity, or claimed by the rule of an older
activity, is not this one's: a movement belongs to at most one activity. An assigned movement takes its category's kind; a movement with no category is income when it is a credit and a cost when it is a debit.
A transfer between the person's own accounts (`tipo` trasferimento, or paired) is neither: a sweep to the personal pool is never income of the activity nor a cost of it.
The tax reserve is the INTERIM default of 23.4 (`none`, `percent_of_net` of a positive month's net, half up, or `fixed_per_period` per month with any activity in it); `computed` is
the tax module's (CF20) and is not built: it answers `null` and says so. It never enters the personal spendable amount (23.2)."""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import rules as RULES
from .store_activity import ActRule, Book
from .types import PlanTx

INTERNAL_TIPO = ("trasferimento",)


def _month(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _claims(rules: Sequence[ActRule], tx: PlanTx) -> Optional[str]:
    """The category key of the first assignment rule (by priority, then id) that matches the movement, or None. The matcher is the rule engine's (plan/rules.py)."""
    for r in sorted(rules, key=lambda x: (x.priority, x.id)):
        if RULES.matches(RULES.Rule(r.id, "", r.category_key, r.conditions), tx):
            return r.category_key
    return None


def kind_of(tx: PlanTx, book: Book, account_ids: frozenset) -> Optional[Tuple[str, str]]:
    """(kind, category key) of a movement for this activity, or None when it is not the activity's or is an own transfer."""
    if tx.pending or tx.tipo in INTERNAL_TIPO:
        return None
    key = book.assigned.get(tx.id)
    if key is None:
        if tx.id in book.elsewhere or _claims(book.earlier, tx) is not None:
            return None                                                       # the person put it in another activity, by hand or by an older activity's rule
        key = _claims(book.rules, tx)
        if key is None and tx.account not in account_ids:
            return None
    if key:
        k = book.categories.get(key)
        if k in ("income", "cost", "capital", "tax_reserve"):
            return k, key
    return ("income" if tx.cents > 0 else "cost"), key or ""


def _tax(rule, net: int, active: bool) -> Optional[int]:
    if rule.method == "percent_of_net":
        return (max(0, net) * rule.rate_bp + 5000) // 10000
    if rule.method == "fixed_per_period":
        return rule.amount_cents if active else 0
    if rule.method == "none":
        return 0
    return None


def ledger(book: Book, txs: Iterable[PlanTx], account_ids: Iterable[str], first: date, last: date) -> Dict[str, Any]:
    """The ledger over [first, last] by calendar month. Money is whole cents; `tax_reserve_cents` is null for `computed`. `by_category` is per key (keys are the person's own)."""
    acc = frozenset(account_ids)
    months: Dict[str, Dict[str, Any]] = {}
    for t in sorted(txs, key=lambda x: (x.day, x.id)):
        if not first <= t.day <= last:
            continue
        got = kind_of(t, book, acc)
        if got is None:
            continue
        kind, key = got
        m = months.setdefault(_month(t.day), {"income": 0, "cost": 0, "capital": 0, "n": 0, "cats": {}})
        amount = t.cents if kind == "income" else -t.cents                    # income counts credits, a cost counts debits; a refund nets against its side
        if kind == "tax_reserve":
            continue                                                          # money the person already set aside is a transfer to a reserve, not a cost
        m[kind] += amount
        m["n"] += 1
        c = m["cats"].setdefault(key or f"({kind})", [kind, 0])
        c[1] += amount
    rows: List[Dict[str, Any]] = []
    for k in sorted(months):
        m = months[k]
        net = m["income"] - m["cost"]
        rows.append({"month": k, "income_cents": m["income"], "cost_cents": m["cost"], "net_cents": net, "capital_cents": m["capital"],
                     "tax_reserve_cents": _tax(book.tax, net, True), "movements": m["n"],
                     "by_category": [{"key": key, "kind": v[0], "cents": v[1]} for key, v in sorted(m["cats"].items())]})
    tax_known = book.tax.method != "computed"
    years: Dict[str, Dict[str, int]] = {}
    for r in rows:
        y = years.setdefault(r["month"][:4], {"income_cents": 0, "cost_cents": 0, "net_cents": 0, "capital_cents": 0, "tax_reserve_cents": 0})
        for f in ("income_cents", "cost_cents", "net_cents", "capital_cents"):
            y[f] += r[f]
        y["tax_reserve_cents"] += r["tax_reserve_cents"] or 0
    notes: List[str] = []
    if not tax_known:
        notes.append("the tax reserve is computed by the tax module, which is not available yet: no figure is given")
    if book.tax.method == "percent_of_net":
        notes.append(f"interim tax reserve: {book.tax.rate_bp / 100:g}% of each month's positive net, a stop-gap you set, not a tax calculation")
    if book.tax.method == "fixed_per_period":
        notes.append("interim tax reserve: a fixed amount for each month with activity, a stop-gap you set, not a tax calculation")
    if not rows:
        notes.append("no movement of this activity in the period")
    return {"activity": {"id": book.activity.id, "label": book.activity.label, "kind": book.activity.kind},
            "from": first.isoformat(), "to": last.isoformat(), "months": rows,
            "years": [{"year": y, **{k: (v if tax_known or k != "tax_reserve_cents" else None) for k, v in sorted(t.items())}} for y, t in sorted(years.items())],
            "tax_method": book.tax.method, "notes": notes}
