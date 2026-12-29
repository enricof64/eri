# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: the bank-feed side of the read contract (SPEC §900).

The bank feed is ERI's own store (the SELECT-only `raw_transactions`, read through
`txsource`), not the portfolio provider's: it is the same in wrapper and native
mode. These builders turn normalised `cashflow.Tx` rows into contract models;
they never read a database themselves.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence

from .. import cashflow
from ..cashflow import Tx
from . import engine
from .contract import (Attention, AttentionCard, BankAccount, Budget, Cashflow, CategorySpend, Categories, DayGroup,
                       Meta, MonthFlow, Recurring, RecurringItem, Sankey, SankeyLink, SankeyNode, TotalBasis,
                       Transaction)

_TYPE = {"entrata": "income", "uscita": "expense", "trasferimento": "transfer", "investimento": "investment"}
FROZEN_DAYS = 14

BANK_BASIS = TotalBasis(includes=["booked movements of the bank accounts the person may see"],
                        excludes=["pending movements", "transfers between the person's own accounts",
                                  "card balances whose detail is not in the feed"],
                        source="bank feed")


def basis(as_of: Optional[date], note: str = "") -> TotalBasis:
    return TotalBasis(includes=BANK_BASIS.includes, excludes=BANK_BASIS.excludes, source=BANK_BASIS.source,
                      as_of=as_of, note=note)


def to_transactions(txs: Sequence[Tx], names: Dict[str, str]) -> List[Transaction]:
    """Stable ids: a hash of the movement's own fields plus its rank among identical ones."""
    seen: Dict[str, int] = defaultdict(int)
    out = []
    for t in txs:
        raw = f"{t.account}|{t.date.isoformat()}|{t.amount:.2f}|{t.desc}"
        n = seen[raw]
        seen[raw] += 1
        tid = hashlib.sha1(f"{raw}|{n}".encode()).hexdigest()[:12]
        out.append(Transaction(id=tid, date=t.date, amount=round(t.amount, 2), description=t.desc, merchant=t.merchant,
                               category=t.categoria, type=_TYPE.get(t.tipo, "expense"), account_id=t.account,
                               account_name=names.get(t.account, ""), joint=t.cointestato))
    return out


def bank_account(meta: Meta, txs: Sequence[Tx], account_id: str, account_name: str, balance: Optional[float],
                 last_feed: Optional[date], q: str = "", category: str = "", direction: str = "all",
                 limit: int = 200, offset: int = 0) -> BankAccount:
    """Transactions of one account, searchable and grouped by day (newest first)."""
    mine = [t for t in txs if t.account == account_id]
    folded = cashflow.fold(q)
    cat = category.strip().lower()
    hits = [t for t in mine
            if (not folded or folded in cashflow.fold(t.desc) or folded in t.merchant.lower() or folded in cashflow.fold(t.merchant))
            and (not cat or cat == t.categoria.lower())
            and (direction == "all" or (direction == "in" and t.amount > 0) or (direction == "out" and t.amount < 0))]
    hits.sort(key=lambda t: (t.date, t.amount), reverse=True)
    page = hits[offset:offset + limit]
    names = {account_id: account_name}
    items = to_transactions(page, names)
    days: Dict[date, List[Transaction]] = defaultdict(list)
    for it in items:
        days[it.date].append(it)
    groups = [DayGroup(date=d, total=round(sum(i.amount for i in v), 2), items=v)
              for d, v in sorted(days.items(), reverse=True)]
    cats = sorted({t.categoria for t in mine if t.categoria})
    note = "balance from the portfolio provider" if balance is not None else ""
    return BankAccount(meta=meta, account_id=account_id, account_name=account_name, balance=balance,
                       basis=basis(last_feed, note), days=groups, count=len(mine), matched=len(hits),
                       total_in=round(sum(t.amount for t in hits if t.amount > 0), 2),
                       total_out=round(-sum(t.amount for t in hits if t.amount < 0), 2), categories=cats)


def cashflow_view(meta: Meta, txs: Sequence[Tx], start: date, end: date, today: date) -> Cashflow:
    ms = engine.month_flows(txs, start, end)
    tot = cashflow.totals(txs)
    cur = today.strftime("%Y-%m")
    full = [m for m in ms if m["month"] != cur and m["count"]]
    avg_in = round(sum(m["income"] for m in full) / len(full), 2) if full else None
    avg_out = round(sum(m["expenses"] for m in full) / len(full), 2) if full else None
    note = "the current month is partial" if end >= today.replace(day=1) else ""
    return Cashflow(meta=meta, start=start, end=end, months=[MonthFlow(**m) for m in ms],
                    income=round(tot["entrate"], 2), expenses=round(tot["uscite"], 2), invested=round(tot["investito"], 2),
                    average_income=avg_in, average_expenses=avg_out, basis=basis(today, note))


def categories_view(meta: Meta, txs: Sequence[Tx], start: date, end: date, today: date) -> Categories:
    """Spending by category against the previous period of equal length, with a 6-month trend each."""
    span = (end - start).days + 1
    prev_start = start - timedelta(days=span)
    now = cashflow.by_category(t for t in txs if t.date >= start)
    before = cashflow.by_category(t for t in txs if prev_start <= t.date < start)
    total = sum(now.values())
    months = [engine.month_back(end.replace(day=1), n).strftime("%Y-%m") for n in range(5, -1, -1)]
    rows = []
    for k, v in sorted(now.items(), key=lambda kv: -kv[1]):
        pv = before.get(k, 0.0)
        rows.append(CategorySpend(category=k, amount=round(v, 2), ratio=round(v / total, 6) if total else 0.0,
                                  previous=round(pv, 2), change_ratio=round(v / pv - 1, 6) if pv else None,
                                  trend=engine.category_trend(txs, k, months)))
    return Categories(meta=meta, start=start, end=end, total=round(total, 2), previous_total=round(sum(before.values()), 2),
                      categories=rows, basis=basis(today, "the trend is the spending of the last 6 months"))


def sankey_view(meta: Meta, txs: Sequence[Tx], start: date, end: date, today: date, top: int = 8) -> Sankey:
    s = engine.sankey([t for t in txs if start <= t.date <= end], top=top)
    return Sankey(meta=meta, start=start, end=end, nodes=[SankeyNode(**n) for n in s["nodes"]],
                  links=[SankeyLink(**ln) for ln in s["links"]], income=s["income"], outflow=s["outflow"],
                  basis=basis(today, "when the period spent more than it earned the gap enters from a deficit node"))


_FREQ_EN = {"settimanale": ("weekly", 7), "mensile": ("monthly", 30), "bimestrale": ("bimonthly", 61), "trimestrale": ("quarterly", 91),
            "semestrale": ("semiannual", 182), "annuale": ("annual", 365)}


def recurring_view(meta: Meta, txs: Sequence[Tx], today: date, shares: Optional[dict] = None) -> Recurring:
    """`shares` (SPEC 1010.1): `{"resolver": Resolver | None, "loans": [...]}`. With it the amounts of a payment on a shared account or a loan are the
    viewer's share and `total_*` keep the full amount; without it every figure is what it always was. The merchant is shown as a readable label and a
    due date already past is moved forward by the cadence (SPEC 1010.3); the detector is not touched."""
    from ..plan import recurring_share, subscriptions as S
    from ..plan.merchants import clean_label
    rec = cashflow.recurring(list(txs), today)
    rows = []
    for r in rec:
        cad, days = _FREQ_EN.get(r["frequenza"], (r["frequenza"], 30))
        nxt = r["prossimo"] if r["attivo"] else None
        if nxt is not None:
            nxt, _was = S.roll_due(nxt, r["ultimo"], cad, days, today)
        rows.append({"merchant": clean_label(r["esercente"]), "category": r["categoria"], "cadence": r["frequenza"], "cad_en": cad, "amount": r["importo"],
                     "fixed": bool(r["fisso"]), "yearly": r["annuo"], "count": int(r["volte"]), "last": r["ultimo"], "next": nxt,
                     "active": bool(r["attivo"]), "joint": bool(r["cointestato"]), "direction": "out", "account_id": r.get("conto", "")})
    if shares:
        shared = recurring_share.apply_shares([dict(x, cadence=x["cad_en"]) for x in rows], "", today, shares.get("resolver"), shares.get("loans", ()))
        rows = [dict(x, **{k: sh[k] for k in ("amount", "yearly", "total_amount", "total_yearly", "share_percent")}) for x, sh in zip(rows, shared)]
    items = [RecurringItem(merchant=x["merchant"], category=x["category"], cadence=x["cadence"], amount=round(x["amount"], 2), fixed=x["fixed"],
                           yearly=round(x["yearly"], 2), count=x["count"], last=x["last"], next=x["next"], active=x["active"], joint=x["joint"],
                           total_amount=round(x["total_amount"], 2) if "total_amount" in x else None,
                           total_yearly=round(x["total_yearly"], 2) if "total_yearly" in x else None,
                           share_percent=x.get("share_percent")) for x in rows]
    return Recurring(meta=meta, items=items, yearly_active=round(sum(i.yearly for i in items if i.active), 2))


def budget_view(meta: Meta, txs: Sequence[Tx], month: str, today: date) -> Budget:
    """Month overview from the bank feed; envelopes stay empty until a provider supplies them."""
    mine = [t for t in txs if t.mese == month]
    tot = cashflow.totals(mine)
    rec = recurring_view(meta, txs, today)
    start = date(int(month[:4]), int(month[5:7]), 1)
    end = engine.month_back(start, -1) - timedelta(days=1)
    cats = categories_view(meta, txs, start, end, today).categories
    saved = tot["entrate"] - tot["uscite"]
    return Budget(meta=meta, month=month, money_in=round(tot["entrate"], 2), money_out=round(tot["uscite"], 2),
                  recurring=rec.yearly_active and round(rec.yearly_active / 12, 2) or 0.0, savings=round(saved, 2),
                  savings_ratio=round(saved / tot["entrate"], 6) if tot["entrate"] > 0 else None, categories=cats,
                  basis=basis(today, "recurring is the monthly share of the active recurring payments"))


def attention(meta: Meta, txs: Sequence[Tx], freshness: Sequence[Dict], names: Dict[str, str], today: date,
              stale: Sequence[tuple] = (), negative_cash: Sequence[tuple] = ()) -> Attention:
    """The «action needed» strip: frozen bank feed, stale prices, negative cash, anomalies."""
    cards: List[AttentionCard] = []
    last_by: Dict[str, date] = {}
    for f in freshness:
        acc = f.get("wealthfolio_account_id")
        d = f.get("last")
        if acc and d and (acc not in last_by or d > last_by[acc]):
            last_by[acc] = d
    for acc, name in names.items():
        last = last_by.get(acc)
        if last is None:
            cards.append(AttentionCard(kind="frozen_account", severity="warn", title=name, detail="no data from the bank feed",
                                       account_id=acc))
        elif (today - last).days > FROZEN_DAYS:
            cards.append(AttentionCard(kind="frozen_account", severity="warn", title=name,
                                       detail=f"no movement for {(today - last).days} days: dormant account or interrupted feed",
                                       account_id=acc, since=last))
    for label, days in stale:
        if days >= 30:
            cards.append(AttentionCard(kind="stale_prices", severity="warn" if days < 90 else "alert", title=label,
                                       detail=f"valuation {days} days old"))
    for acc, label, amount in negative_cash:
        cards.append(AttentionCard(kind="negative_cash", severity="alert", title=label, detail=f"cash {amount:.2f}",
                                   account_id=acc))
    for a in cashflow.anomalies(list(txs), today - timedelta(days=30), 150.0)[:3]:
        t = a["tx"]
        cards.append(AttentionCard(kind="anomaly", severity="info", title=t.merchant, detail=a["perche"], since=t.date,
                                   account_id=t.account))
    return Attention(meta=meta, cards=cards)
