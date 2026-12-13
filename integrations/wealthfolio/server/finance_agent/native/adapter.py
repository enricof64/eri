# SPDX-License-Identifier: AGPL-3.0-only
"""The native adapter of the read contract (SPEC §900, §904): balances and movements in ERI's own store.

It answers the same models as the Wealthfolio adapter. What the store does not hold (positions with prices,
lots, per-period movers, regions and sectors) is declared `false` in `capabilities()` and the screens hide it:
never a zero, never a broken card.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..view import engine
from ..view.adapters import AdapterError, ViewAdapter
from ..view.contract import (AccountSummary, Accounts, Allocation, Component, Goal, Goals, HistoryPoint,
                             InvestmentAccount, Meta, Movement, Movers, NetWorth, Returns, Slice, Source, StaleItem,
                             TotalBasis, TotalLine)
from .model import StoredAccount
from .store import NativeStore

_ASSET_KINDS = ("bank", "savings", "cash", "investment", "other")
_VIEW_KIND = {"bank": "bank", "cash": "bank", "savings": "savings", "investment": "investment", "loan": "loan",
              "other": "other"}
_CLASS_LABEL = {"bank": "Cash", "cash": "Cash", "savings": "Savings", "investment": "Investments", "other": "Other"}
STALE_BALANCE_DAYS = 7


def _dates(start: date, end: date) -> List[date]:
    """Daily up to a month, weekly up to ~7 months, then month ends; always includes the first and the last day."""
    span = (end - start).days
    out = {start, end}
    if span <= 31:
        step = 1
    elif span <= 210:
        step = 7
    else:
        step = 0
    if step:
        d = start
        while d < end:
            out.add(d)
            d += timedelta(days=step)
    else:
        y, m = start.year, start.month
        while True:
            last = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
            if last > end:
                break
            if last > start:
                out.add(last)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return sorted(out)


class NativeAdapter(ViewAdapter):
    id = "eri-native"

    def __init__(self, store: NativeStore, person: str, currency: str = "EUR"):
        self.store, self.person, self.currency = store, person, currency

    def capabilities(self) -> Dict[str, bool]:
        return {"net_worth": True, "history": True, "allocation": True, "accounts": True, "movements": True,
                "performance": True, "goals": True, "bank_feed": True, "consent": True}

    async def _mine(self) -> List[StoredAccount]:
        return [a for a in await self.store.accounts(self.person) if a.active]

    @staticmethod
    def _value(a: StoredAccount) -> float:
        return abs(a.balance) if a.kind == "loan" and a.balance is not None else float(a.balance or 0.0)

    def _src(self, accounts: Sequence[StoredAccount], today: date) -> List[Source]:
        feed = any(not a.manual for a in accounts)
        out = []
        if feed:
            out.append(Source(id="native-feed", label="Bank feed (ERI accounts)", kind="bank_feed", as_of=today))
        if any(a.manual for a in accounts):
            out.append(Source(id="native-manual", label="Statements and typed balances", kind="manual", as_of=today))
        return out or [Source(id="native", label="ERI accounts", kind="manual", as_of=today)]

    # ── net worth ───────────────────────────────────────────────────────────
    async def net_worth(self, period: str, today: date) -> NetWorth:
        accs = await self._mine()
        comps: List[Component] = []
        warnings: List[str] = []
        stale: List[StaleItem] = []
        for a in accs:
            val = self._value(a)
            if a.balance is None:
                warnings.append(f"{a.name}: no balance yet")
            if a.kind == "loan":
                comps.append(Component(key="liability:" + a.id, label=a.name, kind="liability", value=round(val, 2),
                                       manual=a.manual))
            else:
                comps.append(Component(key=a.kind, label=a.name, kind="asset", value=round(val, 2), manual=a.manual))
            if a.balance_at is not None and not a.manual and (today - a.balance_at).days >= STALE_BALANCE_DAYS:
                stale.append(StaleItem(label=a.name, days=(today - a.balance_at).days))
        assets = [c for c in comps if c.kind == "asset"]
        liabs = [c for c in comps if c.kind == "liability"]
        total_assets = round(sum(c.value for c in assets), 2)
        total_liab = round(sum(c.value for c in liabs), 2)
        fin = [c for c in assets if c.key == "investment"]
        src = "ERI accounts"
        note = ("Balances typed or read from a statement file are as of that file." if any(a.manual for a in accs) else "")
        totals = [
            TotalLine(view="total", value=total_assets,
                      basis=TotalBasis(includes=[c.label for c in assets], excludes=[c.label for c in liabs] or ["liabilities"],
                                       source=src, as_of=today, note=note)),
            TotalLine(view="net", value=round(total_assets - total_liab, 2),
                      basis=TotalBasis(includes=[c.label for c in assets] + [f"- {c.label}" for c in liabs], excludes=[],
                                       source=src, as_of=today, note=note)),
            TotalLine(view="financial", value=round(sum(c.value for c in fin), 2),
                      basis=TotalBasis(includes=[c.label for c in fin],
                                       excludes=[c.label for c in assets if c.key != "investment"] + [c.label for c in liabs],
                                       source=src, as_of=today)),
        ]
        hist = await self._history(accs, period, today)
        change_abs = change_ratio = None
        if len(hist) >= 2:
            a, b = hist[0], hist[-1]
            change_abs = round(b.net - a.net, 2)
            change_ratio = round(b.net / a.net - 1, 6) if a.net > 0 else None
        if stale:
            worst = max(stale, key=lambda s: s.days)
            warnings.append(f"{len(stale)} account(s) with an old balance (worst: {worst.label}, {worst.days} days)")
        return NetWorth(meta=self.meta(today, self._src(accs, today), warnings,
                                       ["History is rebuilt backwards from the current balances and the booked movements."]),
                        period=period.upper(), totals=totals, components=comps, stale=stale, history=hist,
                        change_abs=change_abs, change_ratio=change_ratio, contributions_in_period=None)

    async def _history(self, accs: Sequence[StoredAccount], period: str, today: date) -> List[HistoryPoint]:
        movers = [a for a in accs if a.kind != "loan" and a.balance is not None]
        ids = [a.id for a in accs]
        first = None
        if period.upper() == "ALL":
            rows = await self.store.transactions(ids, date(1970, 1, 1), today)
            first = min((r["date"] for r in rows), default=None)
        start = engine.period_start(period, today, first=first)
        if not accs:
            return []
        rows = await self.store.transactions([a.id for a in movers], start - timedelta(days=1), today)
        by: Dict[str, List[Tuple[date, float]]] = defaultdict(list)
        for r in rows:
            by[r["wealthfolio_account_id"]].append((r["date"], float(r["amount"])))
        pts: List[HistoryPoint] = []
        for d in _dates(start, today):
            assets = liabs = 0.0
            for a in accs:
                if a.kind == "loan":
                    liabs += self._value(a)
                    continue
                if a.balance is None:
                    continue
                ref = a.balance_at or today
                moves = by.get(a.id, [])
                if d <= ref:
                    v = a.balance - sum(x for day, x in moves if d < day <= ref)
                else:
                    v = a.balance + sum(x for day, x in moves if ref < day <= d)
                assets += v
            pts.append(HistoryPoint(date=d, net=round(assets - liabs, 2), assets=round(assets, 2),
                                    liabilities=round(liabs, 2)))
        return pts

    # ── accounts ────────────────────────────────────────────────────────────
    def _summary(self, a: StoredAccount) -> AccountSummary:
        kind = _VIEW_KIND.get(a.kind, "other")
        val = self._value(a)
        return AccountSummary(id=a.id, name=a.name, kind=kind, group=a.institution, currency=a.currency,
                              value=round(val, 2), cash=round(val, 2) if kind in ("bank", "savings") else None,
                              invested=round(val, 2) if kind == "investment" else None, as_of=a.balance_at,
                              active=a.active, institution=a.institution or None)

    async def accounts(self, today: date) -> Accounts:
        accs = await self._mine()
        rows = [self._summary(a) for a in sorted(accs, key=lambda a: (a.institution, a.name))]
        basis = TotalBasis(includes=["the balance of every account listed"], excludes=["accounts not linked to ERI"],
                           source="ERI accounts", as_of=today)
        return Accounts(meta=self.meta(today, self._src(accs, today)), accounts=rows, basis=basis)

    # ── allocation ──────────────────────────────────────────────────────────
    async def allocation(self, dimension: str, today: date) -> Allocation:
        dim = dimension.lower()
        accs = [a for a in await self._mine() if a.kind != "loan"]
        if dim == "asset":
            items = [(a.id, a.name, self._value(a)) for a in accs]
        elif dim == "currency":
            by: Dict[str, float] = defaultdict(float)
            for a in accs:
                by[a.currency] += self._value(a)
            items = [(k, k, v) for k, v in by.items()]
        elif dim in ("type", "class"):
            by = defaultdict(float)
            for a in accs:
                by[_CLASS_LABEL.get(a.kind, "Other")] += self._value(a)
            items = [(k, k, v) for k, v in by.items()]
        elif dim in ("region", "sector"):
            raise AdapterError(f"{dim}: the native store does not classify holdings yet")
        else:
            raise AdapterError("dimension must be one of asset, type, class, currency")
        slices = engine.allocation([(k, lbl, v) for k, lbl, v in items if v > 0], top=12)
        total = round(sum(v for _, _, v in items if v > 0), 2)
        basis = TotalBasis(includes=["the balance of every account of the person"], excludes=["liabilities"],
                           source="ERI accounts", as_of=today)
        return Allocation(meta=self.meta(today, self._src(accs, today)), dimension=dim, total=total,
                          slices=[Slice(**s) for s in slices], basis=basis)

    # ── investment-type account: balance and movements, no positions ────────
    async def investment_account(self, account_id: str, period: str, today: date) -> InvestmentAccount:
        acc = next((a for a in await self._mine() if a.id == account_id), None)
        if acc is None:
            raise AdapterError("unknown account")
        if acc.kind not in ("investment", "savings"):
            raise AdapterError("this account is not an investment or savings account")
        rows = await self.store.transactions([acc.id], date(1970, 1, 1), today)
        rows.sort(key=lambda r: (r["date"], r["transaction_id"]), reverse=True)
        moves = [Movement(id=r["transaction_id"][:12], date=r["date"], type="DEPOSIT" if r["amount"] > 0 else "WITHDRAWAL",
                          amount=round(abs(float(r["amount"])), 2), currency=r["currency"], note=r["description"])
                 for r in rows[:200]]
        flows = [(r["date"], float(r["amount"])) for r in rows if r["amount"]]
        ret = Returns(period=period.upper())
        val = self._value(acc)
        if flows and val > 0:
            x = engine.mwr(flows, val, today)
            if x is not None:
                ret.mwr_annualised, ret.source = round(x, 6), "computed"
                ret.notes.append("money-weighted return computed from the dated deposits and withdrawals")
        if ret.source == "none":
            ret.notes.append("returns are not available: the native store holds balances and movements, not positions")
        basis = TotalBasis(includes=["the balance of this account"], excludes=["positions and prices"], source="ERI accounts",
                           as_of=acc.balance_at or today)
        return InvestmentAccount(meta=self.meta(today, self._src([acc], today), list(ret.notes)), account=self._summary(acc),
                                 basis=basis, positions=[], returns=ret, movements=moves)

    async def movers(self, period: str, today: date) -> Movers:
        return Movers(meta=self.meta(today, self._src([], today), ["the native store has no priced positions: no movers"]),
                      period="ALL", best=[], worst=[])

    async def goals(self, today: date) -> Goals:
        mine = {a.id: a for a in await self._mine()}
        out: List[Goal] = []
        for g in await self.store.goals(self.person):
            cur = sum(self._value(mine[i]) for i in g.account_ids if i in mine)
            prog = (cur / g.target) if g.target else 0.0
            out.append(Goal(name=g.name, target=round(g.target, 2), current=round(cur, 2), progress=round(prog, 6),
                            target_date=g.target_date, achieved=g.achieved or prog >= 1.0,
                            on_track=engine.on_track(g.started, g.target_date, today, prog)))
        return Goals(meta=self.meta(today, self._src(list(mine.values()), today)), goals=out)
