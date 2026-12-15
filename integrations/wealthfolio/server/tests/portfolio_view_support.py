# SPDX-License-Identifier: MPL-2.0
"""Shared helpers of the portfolio view tests (SPEC 942, slice P4): a route dump used to pin the flag-off behaviour. Invented data only."""
import json
from pathlib import Path

PREFIX = "/app/view/v1"
BASELINE = Path(__file__).resolve().parent / "fixtures" / "portfolio_view_baseline.json"
PATHS = ["/status", "/net-worth?period=3M", "/net-worth?period=ALL", "/accounts", "/allocation?dimension=asset",
         "/allocation?dimension=type", "/allocation?dimension=class", "/allocation?dimension=currency",
         "/allocation?dimension=region", "/allocation?dimension=sector", "/accounts/acc-inv/investment?period=1Y",
         "/accounts/acc-sav/investment?period=ALL", "/movers?period=1M", "/goals", "/attention", "/overview?period=1M"]


def dump(client, headers):
    """status code and body of every route the portfolio can touch, as one JSON-able dict."""
    out = {}
    for p in PATHS:
        r = client.get(PREFIX + p, headers=headers)
        out[p] = {"status": r.status_code, "body": r.json()}
    return out


def canon(d) -> str:
    return json.dumps(d, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


# ── an invented portfolio (all tickers and amounts are made up) ──────────────
# Base EUR, FIFO, today = 2026-10-12. Hand-worked figures are in the tests.
from datetime import date
from decimal import Decimal

from finance_agent.native.portfolio.classify import ClassRecord
from finance_agent.native.portfolio.lots import EngineConfig
from finance_agent.native.portfolio.source import InMemoryPortfolioSource, InstrumentInfo, PortfolioData
from finance_agent.native.portfolio.types import Activity, ActivityType, CostMethod, FxPoint, PriceKind, PricePoint
from finance_agent.native.portfolio.valuation import InMemoryFx, InMemoryPrices

D = date.fromisoformat
ACC = "acc-inv"


def act(id, day, type, account=ACC, **kw):
    for k in ("quantity", "unit_price", "amount", "fee", "tax", "fx_rate"):
        if kw.get(k) is not None:
            kw[k] = Decimal(str(kw[k]))
    return Activity(id=id, account_id=account, day=D(day), type=ActivityType(type), **kw)


def activities(account=ACC, prefix=""):
    a = account
    return [
        act(prefix + "d1", "2026-01-15", "DEPOSIT", a, amount=10000, currency="EUR"),
        act(prefix + "d2", "2026-02-01", "DEPOSIT", a, amount=1000, currency="USD", fx_rate="0.9"),
        act(prefix + "b1", "2026-01-20", "BUY", a, instrument="i-tst1", quantity=10, unit_price=100, fee=5, amount=1005, currency="EUR"),
        act(prefix + "b2", "2026-02-10", "BUY", a, instrument="i-tst2", quantity=5, unit_price=200, amount=1000, currency="USD", fx_rate="0.9"),
        act(prefix + "s1", "2026-03-10", "SELL", a, instrument="i-tst1", quantity=4, unit_price=120, amount=480, currency="EUR"),
        act(prefix + "v1", "2026-06-01", "DIVIDEND", a, instrument="i-tst1", amount=15, tax=5, currency="EUR"),
        act(prefix + "b3", "2026-07-01", "BUY", a, instrument="i-tst3", quantity=2, unit_price=50, amount=100, currency="EUR"),
        act(prefix + "b4", "2026-08-01", "BUY", a, instrument="i-tst4", quantity=1, unit_price=10, amount=10, currency="EUR"),
    ]


def px(listing, day, close, ccy="EUR", **kw):
    return PricePoint(listing, D(day), Decimal(str(close)), ccy, source=kw.pop("source", "fake-quotes"), **kw)


def prices(extra=()):
    return InMemoryPrices([
        px("i-tst1", "2026-01-20", 100), px("i-tst1", "2026-03-10", 120), px("i-tst1", "2026-09-12", 120), px("i-tst1", "2026-10-12", 130),
        px("i-tst2", "2026-02-10", 200, "USD"), px("i-tst2", "2026-09-11", 200, "USD"), px("i-tst2", "2026-10-09", 220, "USD"),
        px("i-tst3", "2026-07-01", 50), px("i-tst3", "2026-09-12", 45), px("i-tst3", "2026-09-30", 41),
        *extra])                                   # i-tst4 has no price at all


FX = InMemoryFx([FxPoint("EUR", "USD", D("2026-02-01"), Decimal("1.25")), FxPoint("EUR", "USD", D("2026-10-12"), Decimal("1.25"))])
INSTRUMENTS = {"i-tst1": InstrumentInfo("TST1", "Test Fund One"), "i-tst2": InstrumentInfo("TST2", "Test Stock Two"),
               "i-tst3": InstrumentInfo("TST3", "Test Bond Three"), "i-tst4": InstrumentInfo("TST4", "Test Share Four")}
CLASSES = [
    ClassRecord("i-tst1", "justetf", D("2026-10-10"), kind="etf", asset_class="equity",
                regions={"Europe": Decimal("0.6"), "North America": Decimal("0.4")}, sectors={"Tech": Decimal("1")}),
    ClassRecord("i-tst2", "yahoo", D("2026-10-10"), kind="stock", asset_class="equity", regions={"North America": Decimal("1")}),
    ClassRecord("i-tst3", "manual", D("2026-01-01"), kind="bond", asset_class="bond"),
]


def data(acts=None, classes=CLASSES, extra_prices=(), base="EUR"):
    return PortfolioData(activities=activities() if acts is None else acts,
                         config=EngineConfig(base, CostMethod.FIFO, fx=FX), prices=prices(extra_prices),
                         instruments=INSTRUMENTS, classifications=classes)


def source(**by_person):
    return InMemoryPortfolioSource(by_person)
