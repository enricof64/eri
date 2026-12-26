# SPDX-License-Identifier: MPL-2.0
"""Support for the Wealthfolio import and parity tests (SPEC 942, slice P5). Invented people, tickers, accounts and amounts only.

`FakeWealthfolio` implements the `WealthfolioSource` / `ParitySource` Protocols over plain Python data, records every call (a
test asserts nothing but reads happened) and has NO write method. `RawFakeClient` imitates the wrapper's `Wealthfolio` client
(reads plus a recording write) so the REST implementation can be proved to reach it only through `ReadOnlyWealthfolio`.
"""
from datetime import date
from decimal import Decimal
from typing import Any, Dict, List, Optional

from finance_agent.market import core
from finance_agent.native import history as H
from finance_agent.native.portfolio import instruments as INS
from finance_agent.native.portfolio import parity as PAR
from finance_agent.native.portfolio import perf_inputs
from finance_agent.native.portfolio import valuation as VAL
from finance_agent.native.portfolio import wf_import as WI
from finance_agent.native.portfolio.store import PortfolioAccount, StoredPrice, utcnow
from finance_agent.native.portfolio.types import CostMethod, PriceKind, PricePoint

TODAY = date(2026, 12, 15)
BOUNDARY = date(2026, 7, 1)
CAROL = "carol"
REF, REF2 = "wf-acct-aaa", "wf-acct-bbb"           # Wealthfolio account ids
NATIVE, NATIVE2 = "nat-brokerage", "nat-pension"
ASSET = "wf-asset-0001"
SENTINEL_NAME = "Quokka Holdings Plc"                 # names, tickers, ids and amounts the privacy tests look for in every output
SENTINEL_TICKER = "QKKA"
SENTINEL_AMOUNT = "98765.4321"


def isin(body="XX000000000"):
    for c in "0123456789":
        if core.isin_ok(body + c):
            return body + c
    raise AssertionError


ISIN_A = isin("XX000000001")


def row(id, day, type, **kw):
    """A raw Wealthfolio activity (REST shape: activityType, assetId, assetSymbol, unitPrice ...)."""
    out = {"id": id, "date": day + "T00:00:00Z", "activityType": type, "currency": "EUR", "accountId": REF, "isDraft": False}
    if kw.pop("asset", False):
        out.update({"assetId": ASSET, "assetSymbol": SENTINEL_TICKER, "symbolName": SENTINEL_NAME, "isin": ISIN_A, "exchangeMic": "XETR",
                    "quoteCcy": "EUR"})
    out.update(kw)
    return out


def history_rows():
    """The hand-worked portfolio. After the split: 40 units; the sale relieves 15 of the first lot (FIFO)."""
    return [
        row("a-1", "2026-01-05", "DEPOSIT", amount=10000, comment="salary " + SENTINEL_NAME),
        row("a-2", "2026-01-10", "BUY", asset=True, quantity=10, unitPrice=100, fee=1),
        row("a-3", "2026-02-10", "BUY", asset=True, quantity=10, unitPrice=110, fee=1),
        row("a-4", "2026-03-01", "SPLIT", asset=True, splitRatio=2),
        row("a-5", "2026-04-15", "DIVIDEND", asset=True, amount="8.40", tax="3.60"),
        row("a-6", "2026-05-20", "SELL", asset=True, quantity=15, unitPrice=60, fee="1.5"),
        row("a-7", "2026-06-10", "WITHDRAWAL", amount=200),
        row("a-8", "2026-06-20", "DEPOSIT", amount=50, comment="[eri-feed:" + "ab" * 12 + "]"),     # written by ERI's own feed: skipped
    ]


AFTER = [row("a-9", "2026-07-15", "BUY", asset=True, quantity=1, unitPrice=61)]       # on the native side of the boundary


class FakeWealthfolio:
    """Both Protocols. Figures are plain attributes the tests set; every method records its name in `calls`."""

    def __init__(self, activities: Optional[Dict[str, list]] = None, accounts: Optional[list] = None):
        self.acts = {k: [dict(r) for r in v] for k, v in (activities or {REF: history_rows()}).items()}
        self.accts = accounts if accounts is not None else [{"id": REF, "currency": "EUR", "accountType": "SECURITIES", "name": "Brokerage"}]
        self.calls: List[str] = []
        self.hold: Dict[str, list] = {}
        self.val: Dict[str, Any] = {}
        self.series: Dict[str, Optional[dict]] = {}
        self.perf: Dict[Any, Any] = {}
        self.alloc: Dict[str, dict] = {}
        self.quote: Dict[str, Optional[dict]] = {}
        self.real: Dict[str, Optional[dict]] = {}

    async def accounts(self):
        self.calls.append("accounts")
        return list(self.accts)

    async def activities(self, account):
        self.calls.append("activities")
        return [dict(r) for r in self.acts.get(account, [])]

    async def holdings(self, account):
        self.calls.append("holdings")
        return list(self.hold.get(account, []))

    async def valuation(self, account):
        self.calls.append("valuation")
        return self.val.get(account)

    async def valuation_series(self, account, days):
        self.calls.append("valuation_series")
        s = self.series.get(account)
        return None if s is None else {d: s[d] for d in days if d in s}

    async def performance(self, account, period, start, end):
        self.calls.append("performance")
        return self.perf.get((account, period))

    async def allocations(self, account):
        self.calls.append("allocations")
        return dict(self.alloc.get(account, {}))

    async def quotes(self, identity, start, end):
        self.calls.append("quotes")
        q = self.quote.get(identity.asset_id)
        return None if q is None else {d: v for d, v in q.items() if start <= d <= end}

    async def realised_by_year(self, account):
        self.calls.append("realised_by_year")
        return self.real.get(account)


class RawFakeClient:
    """The wrapper's `Wealthfolio` client, as far as the REST source touches it, plus a recording WRITE it must never reach."""

    def __init__(self, fake: FakeWealthfolio):
        self.fake, self.writes, self.closed = fake, [], False

    async def accounts(self):
        return await self.fake.accounts()

    async def activities(self, account="", types=None, dal="", al="", limit=500):
        rows = await self.fake.activities(account)
        return rows[:limit]

    async def put_manual_quote(self, *a, **k):          # a write: must stay unreachable
        self.writes.append(("put_manual_quote", a, k))

    async def do_import(self, *a, **k):
        self.writes.append(("do_import", a, k))

    async def aclose(self):
        self.closed = True


class World:
    def __init__(self, be, fake):
        self.be, self.store, self.fake = be, be.store, fake
        self.aliases = H.MemoryAliasStore()


async def make_world(be, fake=None, *, method=CostMethod.FIFO, two=False) -> World:
    """Native investment account(s) with an alias to the Wealthfolio ids, and the instrument mapped by its Wealthfolio asset id."""
    fake = fake or FakeWealthfolio()
    w = World(be, fake)
    await be.account(CAROL, NATIVE, cost_basis_method=method)
    await w.aliases.set(CAROL, REF, NATIVE)
    if two:
        await be.account(CAROL, NATIVE2)
        await w.aliases.set(CAROL, REF2, NATIVE2)
    return w


async def add_instrument(w: World, currency="EUR"):
    inst = await INS.create_instrument(w.store, CAROL, currency=currency, name=SENTINEL_NAME, isin=ISIN_A, ticker=SENTINEL_TICKER,
                                       exchange_mic="XETR")
    await INS.map_identifier(w.store, CAROL, inst.id, "wealthfolio", ASSET, "")
    return inst


async def add_prices(w: World, inst, points: Dict[date, str]):
    rows = [StoredPrice(PricePoint(inst.listing, d, Decimal(v), "EUR", False, "fixture", PriceKind.PROVIDER), utcnow(), False, "")
            for d, v in points.items()]
    await w.store.put_prices(rows)


def prices():
    """A closing price at every month end, plus the last two days before `TODAY`."""
    out = {}
    for m in range(1, 13):
        last = (date(2026, m + 1, 1) if m < 12 else date(2027, 1, 1))
        d = date.fromordinal(last.toordinal() - 1)
        if d <= TODAY:
            out[d] = str(50 + m)
    out[date(2026, 12, 14)] = "62"
    out[date(2026, 12, 15)] = "62.5"
    return out


async def run_import(w: World, *, boundary=BOUNDARY, create=False, env=None, expect=None):
    plan = await WI.build_plan(w.fake, w.store, w.aliases, CAROL, WI.Boundary(boundary), [REF], create_instruments=create, env=env)
    return plan, (await WI.commit(w.store, CAROL, plan, *(expect or (plan.new, plan.doubtful)), env=env))



async def clean_world(be, **kw) -> World:
    """The hand-worked portfolio imported, with Wealthfolio's figures set to what the native engine MUST give (worked by hand):
    25 units at cost 1351.25, closing price 62.50, cash 8604.90, income 8.40, realised 147.75."""
    w = await make_world(be, **kw)
    inst = await add_instrument(w)
    await add_prices(w, inst, prices())
    await run_import(w)
    f = w.fake
    f.hold[REF] = [PAR.WfHolding(WI.Identity(asset_id=ASSET, ticker=SENTINEL_TICKER, isin=ISIN_A, mic="XETR", currency="EUR"), False, "EUR",
                                 Decimal(25), Decimal("1351.25"), Decimal("1562.5")),
                   PAR.WfHolding(WI.Identity(currency="EUR"), True, "EUR", Decimal("8604.90"), None, Decimal("8604.90"))]
    f.val[REF] = PAR.WfValuation(Decimal("10167.40"), TODAY)
    f.quote[ASSET] = {d: Decimal(v) for d, v in prices().items()}
    f.real[REF] = {2026: Decimal("147.75")}
    nat = await PAR.load_native(w.store, CAROL, NATIVE, TODAY)
    series = VAL.daily_series(nat.result, NATIVE, nat.book.prices, nat.book.fx, nat.first, TODAY)
    for code in PAR.PERIODS:
        p = perf_inputs.performance(series, code, TODAY)
        f.perf[(REF, code)] = PAR.WfPerf(None if p.twr is None else Decimal(str(p.twr)),
                                          None if p.mwr_annualised is None else Decimal(str(p.mwr_annualised)))
    return w


async def check(w: World, *, signoff=None, to=TODAY, env=None, tol=None, today=TODAY):
    return await PAR.compare(w.fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF], to=to, today=today,
                             tol=tol or PAR.Tolerances(), signoff=signoff, env=env)
