# SPDX-License-Identifier: MPL-2.0
"""ERI Finance: adapters of the read contract (SPEC §900).

An adapter turns ONE provider into the neutral models of `contract.py`. It is
read-only by construction: the Wealthfolio adapter receives a
`ReadOnlyWealthfolio`, an object that simply does not have a write method.
New providers (Ghostfolio, the native ERI store) implement `ViewAdapter` and
declare what they can supply in `capabilities()`: a screen hides what an
adapter cannot supply, it never shows a broken card.
"""
from __future__ import annotations

import abc
from datetime import date
from typing import Any, Dict, List, Optional

from .. import portfolio
from . import engine
from .contract import (AccountSummary, Accounts, Allocation, Component, Dividend, Goal, Goals, HistoryPoint,
                       InvestmentAccount, Meta, Movement, Mover, Movers, NetWorth, Position, Returns, Slice,
                       Source, StaleItem, TotalBasis, TotalLine)

CAPABILITY_KEYS = ("net_worth", "history", "allocation", "allocation_look_through", "accounts", "positions",
                   "performance", "lots", "movements", "dividends", "movers", "movers_period", "goals",
                   "envelopes", "loans", "bank_feed", "consent")


class AdapterError(Exception):
    pass


class ViewAdapter(abc.ABC):
    """What a screen can ask of any provider."""
    id = "adapter"
    currency = "EUR"

    @abc.abstractmethod
    def capabilities(self) -> Dict[str, bool]: ...

    @abc.abstractmethod
    async def net_worth(self, period: str, today: date) -> NetWorth: ...

    @abc.abstractmethod
    async def accounts(self, today: date) -> Accounts: ...

    @abc.abstractmethod
    async def allocation(self, dimension: str, today: date) -> Allocation: ...

    @abc.abstractmethod
    async def investment_account(self, account_id: str, period: str, today: date) -> InvestmentAccount: ...

    @abc.abstractmethod
    async def movers(self, period: str, today: date) -> Movers: ...

    @abc.abstractmethod
    async def goals(self, today: date) -> Goals: ...

    def meta(self, today: date, sources: Optional[List[Source]] = None, warnings: Optional[List[str]] = None,
             assumptions: Optional[List[str]] = None) -> Meta:
        caps = {k: False for k in CAPABILITY_KEYS}
        caps.update(self.capabilities())
        return Meta(provider=self.id, as_of=today, currency=self.currency, sources=sources or [],
                    warnings=warnings or [], assumptions=assumptions or [], capabilities=caps)


class ReadOnlyWealthfolio:
    """The reads of `Wealthfolio`, nothing else. A write method is not hidden:
    it is absent, so a bug here cannot write."""
    _READS = frozenset({"accounts", "current", "holdings", "allocations", "net_worth", "net_worth_history",
                        "performance", "goals", "fx", "activities", "assets", "latest_quotes", "aclose"})

    def __init__(self, wf: Any):
        object.__setattr__(self, "_wf", wf)

    def __getattr__(self, name: str) -> Any:
        if name in self._READS:
            return getattr(object.__getattribute__(self, "_wf"), name)
        raise AttributeError(f"{name}: the view adapter is read-only")

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("the view adapter is read-only")


# ── Wealthfolio ─────────────────────────────────────────────────────────────

_INVESTMENT_TYPES = {"SECURITIES", "CRYPTO", "INVESTMENT", "PENSION"}
_FINANCIAL_CATEGORIES = {"investments"}
_ALLOCATION_KEYS = {"type": "securityTypes", "class": "assetClasses", "region": "regions", "sector": "sectors"}


def _iso(s: Any) -> Optional[date]:
    return portfolio.day(s)


class WealthfolioAdapter(ViewAdapter):
    id = "wealthfolio"

    def __init__(self, wf: Any, currency: str = "EUR"):
        self.wf = wf if isinstance(wf, ReadOnlyWealthfolio) else ReadOnlyWealthfolio(wf)
        self.currency = currency

    def capabilities(self) -> Dict[str, bool]:
        return {"net_worth": True, "history": True, "allocation": True, "accounts": True, "positions": True,
                "performance": True, "movements": True, "dividends": True, "movers": True, "goals": True}

    def _src(self, today: date, label: str = "Wealthfolio") -> List[Source]:
        return [Source(id="wealthfolio", label=label, kind="provider", as_of=today)]

    # ── net worth ───────────────────────────────────────────────────────────
    async def net_worth(self, period: str, today: date) -> NetWorth:
        nw = await self.wf.net_worth()
        assets = nw.get("assets") or {}
        liab = nw.get("liabilities") or {}
        as_of = _iso(nw.get("date")) or today
        comps: List[Component] = []
        for c in assets.get("breakdown") or []:
            key = str(c.get("category") or c.get("name") or "")
            comps.append(Component(key=key, label=str(c.get("name") or key), kind="asset",
                                   value=portfolio.f(c.get("value")),
                                   manual=key.lower() not in ("investments", "cash")))
        for c in liab.get("breakdown") or []:
            nm = str(c.get("name") or "liability")
            comps.append(Component(key="liability:" + nm, label=nm, kind="liability", value=portfolio.f(c.get("value")),
                                   manual=True))
        total_assets = portfolio.f(assets.get("total"))
        total_liab = portfolio.f(liab.get("total"))
        net = portfolio.f(nw.get("netWorth"))
        fin = sum(c.value for c in comps if c.kind == "asset" and c.key.lower() in _FINANCIAL_CATEGORIES)
        asset_labels = [c.label for c in comps if c.kind == "asset"]
        liab_labels = [c.label for c in comps if c.kind == "liability"]
        manual = [c.label for c in comps if c.kind == "asset" and c.manual]
        src = "Wealthfolio"
        note = ("Manually valued assets (" + ", ".join(manual) + ") are estimates entered by hand.") if manual else ""
        totals = [
            TotalLine(view="total", value=total_assets,
                      basis=TotalBasis(includes=asset_labels, excludes=liab_labels or ["liabilities"], source=src,
                                       as_of=as_of, note=note)),
            TotalLine(view="net", value=net,
                      basis=TotalBasis(includes=asset_labels + [f"- {x}" for x in liab_labels], excludes=[],
                                       source=src, as_of=as_of, note=note)),
            TotalLine(view="financial", value=fin,
                      basis=TotalBasis(includes=[c.label for c in comps if c.kind == "asset"
                                                 and c.key.lower() in _FINANCIAL_CATEGORIES],
                                       excludes=[c.label for c in comps if c.kind == "asset"
                                                 and c.key.lower() not in _FINANCIAL_CATEGORIES] + liab_labels,
                                       source=src, as_of=as_of)),
        ]
        stale = [StaleItem(label=str(s.get("name") or "?"), days=int(portfolio.f(s.get("daysStale"))))
                 for s in nw.get("staleAssets") or []]
        start = engine.period_start(period, today, first=engine.month_back(today, 120))
        raw = await self.wf.net_worth_history(start.isoformat(), today.isoformat())
        hist: List[HistoryPoint] = []
        for p in sorted(raw, key=lambda p: str(p.get("date"))):
            d = _iso(p.get("date"))
            if d is None:
                continue
            n = portfolio.f(p.get("netWorth"))
            li = portfolio.f(p.get("totalLiabilities"))
            hist.append(HistoryPoint(date=d, net=n, assets=n + li, liabilities=li,
                                     portfolio=portfolio.f(p.get("portfolioValue")) if p.get("portfolioValue") is not None else None,
                                     net_contribution=portfolio.f(p.get("netContribution"))
                                     if p.get("netContribution") is not None else None))
        change_abs = change_ratio = contrib = None
        if len(hist) >= 2:
            a, b = hist[0], hist[-1]
            change_abs = round(b.net - a.net, 2)
            change_ratio = round(b.net / a.net - 1, 6) if a.net > 0 else None
            if a.net_contribution is not None and b.net_contribution is not None:
                contrib = round(b.net_contribution - a.net_contribution, 2)
        warn = [f"{len(stale)} asset(s) with a stale valuation (worst: {max(stale, key=lambda s: s.days).label}, "
                f"{max(s.days for s in stale)} days)"] if stale else []
        return NetWorth(meta=self.meta(today, self._src(as_of), warn), period=period.upper(), totals=totals,
                        components=comps, stale=stale, history=hist, change_abs=change_abs,
                        change_ratio=change_ratio, contributions_in_period=contrib)

    # ── accounts ────────────────────────────────────────────────────────────
    async def _accounts(self) -> List[Dict[str, Any]]:
        return await self.wf.accounts()

    def _summary(self, a: Dict[str, Any], v: Dict[str, Any]) -> AccountSummary:
        t = str(a.get("accountType") or "").upper()
        kind = "investment" if t in _INVESTMENT_TYPES else ("bank" if t == "CASH" else "other")
        return AccountSummary(id=str(a.get("id")), name=str(a.get("name") or a.get("id")), kind=kind,
                              group=str(a.get("group") or ""), currency=str(a.get("currency") or self.currency),
                              value=portfolio.f(v.get("totalValueBase")), cash=portfolio.f(v.get("cashBalanceBase")),
                              invested=portfolio.f(v.get("investmentMarketValueBase")),
                              wrapper=portfolio.wrapper(a), as_of=_iso(v.get("sourceDataAsOf")),
                              active=bool(a.get("isActive", True)))

    async def accounts(self, today: date) -> Accounts:
        accs = await self._accounts()
        cur = await self.wf.current()
        per = {x.get("accountId"): x for x in cur.get("accounts") or []}
        rows = [self._summary(a, per.get(a.get("id"), {})) for a in
                sorted(accs, key=lambda a: (str(a.get("group") or ""), str(a.get("name"))))]
        s = cur.get("summary") or {}
        basis = TotalBasis(includes=["cash and invested value of every account listed"],
                           excludes=["manually valued assets (property, vehicles, collectibles)", "liabilities"],
                           source="Wealthfolio", as_of=today)
        meta = self.meta(today, self._src(today))
        if not rows and s:
            meta.warnings.append("no accounts returned")
        return Accounts(meta=meta, accounts=rows, basis=basis)

    # ── allocation ──────────────────────────────────────────────────────────
    async def allocation(self, dimension: str, today: date) -> Allocation:
        dim = dimension.lower()
        warnings: List[str] = []
        coverage: Optional[float] = None
        holdings = await self.wf.holdings()
        sec = [h for h in holdings if str(h.get("holdingType") or "").lower() != "cash"]
        total = sum(portfolio.base(h.get("marketValue")) for h in sec)
        if dim == "asset":
            items = [((h.get("instrument") or {}).get("symbol") or "?", (h.get("instrument") or {}).get("name")
                      or (h.get("instrument") or {}).get("symbol") or "?", portfolio.base(h.get("marketValue")))
                     for h in sec]
            slices = engine.allocation(items, top=12)
        elif dim == "currency":
            cur = await self.wf.current()
            split = portfolio.currency_split(holdings, (cur.get("summary") or {}).get("cashCurrencySplit") or [])
            total = sum(split.values())
            slices = engine.allocation([(k, k, v) for k, v in split.items()])
        elif dim in _ALLOCATION_KEYS:
            tax = (await self.wf.allocations()).get(_ALLOCATION_KEYS[dim]) or {}
            rows = portfolio.alloc_rows(tax)
            slices = engine.allocation([(lbl, lbl, v) for lbl, v, _ in rows])
            covered = sum(v for _, v, _ in rows)
            if total > 0:
                coverage = round(min(1.0, covered / total), 6)
                if coverage < 0.95:
                    warnings.append(f"classification covers {coverage * 100:.0f} % of the portfolio")
        else:
            raise AdapterError("dimension must be one of asset, type, class, currency, region, sector")
        basis = TotalBasis(includes=["investment holdings valued at the latest price"],
                           excludes=["bank accounts", "manually valued assets", "liabilities"] if dim != "currency"
                           else ["manually valued assets", "liabilities"],
                           source="Wealthfolio", as_of=today)
        return Allocation(meta=self.meta(today, self._src(today), warnings), dimension=dim, total=round(total, 2),
                          slices=[Slice(**s) for s in slices], coverage_ratio=coverage, basis=basis)

    # ── investment account ──────────────────────────────────────────────────
    async def investment_account(self, account_id: str, period: str, today: date) -> InvestmentAccount:
        accs = {str(a.get("id")): a for a in await self._accounts()}
        acc = accs.get(account_id)
        if acc is None:
            raise AdapterError("unknown account")
        cur = await self.wf.current(account_id)
        per = {x.get("accountId"): x for x in cur.get("accounts") or []}
        summary = self._summary(acc, per.get(account_id, {}))
        hold = await self.wf.holdings(account_id)
        rows = portfolio.holding_rows(hold, {account_id: summary.name})
        total_mv = sum(r["valore"] for r in rows) or 1.0
        positions = [Position(symbol=r["simbolo"], name=r["nome"], quantity=r["quantita"], value=round(r["valore"], 2),
                              cost=round(r["costo"], 2) if r["costo"] else None,
                              gain=round(r["pl"], 2) if r["costo"] else None,
                              gain_ratio=round(r["pl_pct"], 6) if r["costo"] else None,
                              weight=round(r["valore"] / total_mv, 6), currency=r["valuta"], as_of=_iso(r["asof"]))
                     for r in rows]
        acts = await self.wf.activities(account=account_id, limit=2000)
        movements = [self._movement(a) for a in acts[:200]]
        divs = [Dividend(date=d, symbol=str(a.get("assetSymbol") or ""), amount=round(abs(portfolio.f(a.get("amount"))), 2))
                for a in acts if str(a.get("activityType") or "").upper() == "DIVIDEND"
                for d in [_iso(a.get("date"))] if d]
        returns = await self._returns(account_id, period, today, acts, summary.value, rows)
        returns.dividends = round(sum(x.amount for x in divs), 2) if divs else 0.0
        returns.fees = round(sum(abs(portfolio.f(a.get("fee"))) + (abs(portfolio.f(a.get("amount")))
                                                                    if str(a.get("activityType")).upper() == "FEE" else 0.0)
                                 for a in acts), 2)
        basis = TotalBasis(includes=["cash and securities of this account"],
                           excludes=["other accounts", "pending orders"], source="Wealthfolio", as_of=summary.as_of or today)
        warn = list(returns.notes)
        return InvestmentAccount(meta=self.meta(today, self._src(today), warn), account=summary, basis=basis,
                                 positions=positions, returns=returns, movements=movements, dividends=divs)

    @staticmethod
    def _movement(a: Dict[str, Any]) -> Movement:
        q = a.get("quantity")
        p = a.get("unitPrice")
        return Movement(id=str(a.get("id")), date=_iso(a.get("date")) or date(1970, 1, 1),
                        type=str(a.get("activityType") or ""), symbol=str(a.get("assetSymbol") or ""),
                        quantity=portfolio.f(q) if q is not None else None, price=portfolio.f(p) if p is not None else None,
                        amount=portfolio.f(a.get("amount")), fee=portfolio.f(a.get("fee")),
                        currency=str(a.get("currency") or "EUR"), note=str(a.get("comment") or ""))

    async def _returns(self, account_id: str, period: str, today: date, acts: List[Dict[str, Any]],
                       value: float, rows: List[Dict[str, Any]]) -> Returns:
        code = period.upper()
        start = engine.period_start(code, today, first=None) if code != "ALL" else None
        perf = await self.wf.performance(account_id, start.isoformat() if start else "", today.isoformat())
        twr, irr, warn = portfolio.returns_line(perf)
        r = perf.get("returns") or {}
        ret = Returns(period=code, notes=list(warn))
        ret.unrealised_gain = round(sum(x["pl"] for x in rows if x["costo"]), 2) if rows else None
        if r.get("twr") is not None:
            ret.twr = round(portfolio.f(r.get("twr")), 6)
            ret.twr_annualised = round(twr, 6) if twr is not None else None
            ret.source = "provider"
        if irr is not None:
            ret.mwr_annualised = round(irr, 6)
            ret.source = "provider"
        if ret.mwr_annualised is None and acts:
            flows = portfolio.flows_from_activities(acts)
            if flows and value > 0:
                x = portfolio.xirr(flows + [(today, value)])
                if x is not None:
                    ret.mwr_annualised = round(x, 6)
                    ret.source = "computed" if ret.source == "none" else ret.source
                    ret.notes.append("money-weighted return computed from the dated deposits and withdrawals")
        if ret.source == "none":
            ret.notes.append("returns are not available for this account")
        return ret

    # ── movers, goals ───────────────────────────────────────────────────────
    async def movers(self, period: str, today: date) -> Movers:
        hold = await self.wf.holdings()
        rows = [r for r in portfolio.holding_rows(hold, {}) if r["costo"]]
        ms = [Mover(symbol=r["simbolo"], name=r["nome"], value=round(r["valore"], 2), change_abs=round(r["pl"], 2),
                    change_ratio=round(r["pl_pct"], 6)) for r in rows]
        by_ratio = sorted(ms, key=lambda m: (m.change_ratio if m.change_ratio is not None else 0.0), reverse=True)
        best = [m for m in by_ratio if (m.change_ratio or 0) > 0][:5]
        worst = [m for m in reversed(by_ratio) if (m.change_ratio or 0) < 0][:5]
        warn = []
        if period.upper() != "ALL":
            warn.append("movers are measured since purchase (ALL): per-period moves need price history")
        return Movers(meta=self.meta(today, self._src(today), warn), period="ALL", best=best, worst=worst)

    async def goals(self, today: date) -> Goals:
        out: List[Goal] = []
        for g in await self.wf.goals():
            name = str(g.get("title") or g.get("name") or "Goal")
            target = portfolio.f(g.get("targetAmount") or g.get("target") or (g.get("summary") or {}).get("targetAmount"))
            cur = portfolio.f(g.get("currentAmount") or g.get("currentValue") or (g.get("summary") or {}).get("currentValue")
                              or (g.get("summary") or {}).get("currentAmount"))
            prog = (cur / target) if target else portfolio.f(g.get("progress"))
            td = _iso(g.get("targetDate") or g.get("deadline") or g.get("dueDate"))
            started = _iso(g.get("startDate") or g.get("createdAt"))
            out.append(Goal(name=name, target=round(target, 2), current=round(cur, 2), progress=round(prog, 6),
                            target_date=td, achieved=bool(g.get("isAchieved")),
                            on_track=engine.on_track(started, td, today, prog)))
        return Goals(meta=self.meta(today, self._src(today)), goals=out)
