# SPDX-License-Identifier: MPL-2.0
"""ERI Finance read contract (SPEC §900, §905): one EXAMPLE response per route, all numbers INVENTED.

The examples are the fixtures every client parses (Kotlin `:core:finance`, the web demo): they are built here with
the contract's own models, so they validate by construction, with fixed dates so the files never go stale. They
are committed under `integrations/portfolio-tracker/contract/finance-read-v1/examples/`; a test fails when the committed
files differ from what this module produces.

    python3 -m finance_agent.view.examples --write ../contract/finance-read-v1/examples
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any, Dict

from . import contract as C

AS_OF = date(2026, 12, 10)

_EXCL_OTHER = ["Accounts not connected", "Cars and collectibles at a manual price"]


def _caps(**over: bool) -> Dict[str, bool]:
    base = {"net_worth": True, "allocation": True, "returns": True, "movements": True, "dividends": True,
            "bank_feed": True, "lots": False, "envelopes": False, "movers_period": False, "sparklines": False,
            "consent": False}
    base.update(over)
    return base


def _meta() -> C.Meta:
    return C.Meta(
        provider="example", as_of=AS_OF, currency="EUR",
        sources=[C.Source(id="prov", label="Example provider", kind="provider", as_of=AS_OF),
                 C.Source(id="bank", label="Example bank feed", kind="bank_feed", as_of=date(2026, 12, 9)),
                 C.Source(id="man", label="Manual valuations", kind="manual", as_of=date(2026, 11, 1))],
        warnings=["Two prices are older than 30 days."],
        assumptions=["Returns are computed from dated flows when the provider has none."],
        capabilities=_caps())


def _basis(source: str = "Example provider", note: str = "") -> C.TotalBasis:
    return C.TotalBasis(includes=["Investment accounts", "Cash accounts", "Manual valuations"],
                        excludes=list(_EXCL_OTHER), source=source, as_of=AS_OF, note=note)


def _net_worth() -> C.NetWorth:
    hist = [C.HistoryPoint(date=date(2026, m, 1), net=n, assets=a, liabilities=a - n, portfolio=p, net_contribution=k)
            for m, n, a, p, k in [(7, 200000, 330000, 16000, 12000), (8, 204000, 331000, 16800, 12000),
                                  (9, 208500, 332500, 17500, 13500), (10, 213000, 334000, 18200, 13500),
                                  (11, 221000, 335500, 19000, 14000), (12, 229000, 337000, 20000, 14000)]]
    return C.NetWorth(
        meta=_meta(), period="6M",
        totals=[C.TotalLine(view="total", value=337000, basis=_basis()),
                C.TotalLine(view="net", value=229000, basis=_basis(note="Mortgage subtracted.")),
                C.TotalLine(view="financial", value=20000, basis=C.TotalBasis(
                    includes=["Investment accounts"], excludes=["Cash accounts", "Property"],
                    source="Example provider", as_of=AS_OF))],
        components=[C.Component(key="property", label="Properties", kind="asset", value=300000, manual=True),
                    C.Component(key="portfolio", label="Investments", kind="asset", value=20000),
                    C.Component(key="cash", label="Cash", kind="asset", value=17000),
                    C.Component(key="mortgage", label="Mortgage", kind="liability", value=108000)],
        stale=[C.StaleItem(label="World ETF", days=94)], history=hist,
        change_abs=29000, change_ratio=0.145, contributions_in_period=2000)


def _goals() -> C.Goals:
    return C.Goals(meta=_meta(), goals=[
        C.Goal(name="Independence", target=600000, current=229000, progress=0.3817, target_date=date(2046, 1, 1),
               on_track=True),
        C.Goal(name="Holiday", target=3000, current=3000, progress=1.0, achieved=True)])


def _attention() -> C.Attention:
    return C.Attention(meta=_meta(), cards=[
        C.AttentionCard(kind="stale_prices", severity="warn", title="Two prices are old",
                        detail="World ETF has not been priced for 94 days.", since=date(2026, 9, 7)),
        C.AttentionCard(kind="frozen_account", severity="alert", title="A bank feed stopped",
                        detail="Joint account: last transaction 41 days ago.", account_id="acc-joint",
                        since=date(2026, 10, 30)),
        C.AttentionCard(kind="negative_cash", severity="info", title="Cash below zero in one account",
                        account_id="a-pea")])


def _movers() -> C.Movers:
    return C.Movers(meta=_meta(), period="1M",
                    best=[C.Mover(symbol="WLD", name="World ETF", value=9000, change_abs=450, change_ratio=0.0526)],
                    worst=[C.Mover(symbol="EUS", name="Europe small caps", value=2400, change_abs=-90,
                                   change_ratio=-0.0361)])


def _accounts() -> C.Accounts:
    return C.Accounts(meta=_meta(), basis=_basis(), accounts=[
        C.AccountSummary(id="a-pea", name="Equity plan", kind="investment", group="Investments", value=14000,
                         cash=500, invested=13500, wrapper="PEA", as_of=AS_OF, institution="Example Bank"),
        C.AccountSummary(id="a-life", name="Life insurance", kind="investment", group="Investments", value=6000,
                         invested=6000, wrapper="Life", as_of=AS_OF),
        C.AccountSummary(id="acc-alice", name="Current account", kind="bank", group="Cash", value=2400,
                         as_of=date(2026, 12, 9), institution="Example Bank"),
        C.AccountSummary(id="acc-joint", name="Joint account", kind="bank", group="Cash", value=1800,
                         as_of=date(2026, 10, 30)),
        C.AccountSummary(id="a-loan", name="Home loan", kind="loan", group="Loans", value=-108000)])


def _allocation() -> C.Allocation:
    return C.Allocation(meta=_meta(), dimension="class", total=20000, coverage_ratio=0.85, basis=_basis(), slices=[
        C.Slice(key="equity", label="Equities", value=15000, ratio=0.75),
        C.Slice(key="bond", label="Bonds", value=3000, ratio=0.15),
        C.Slice(key="cash", label="Cash", value=2000, ratio=0.10)])


def _investment() -> C.InvestmentAccount:
    acc = _accounts().accounts[0]
    return C.InvestmentAccount(
        meta=_meta(), account=acc, basis=_basis(),
        positions=[C.Position(symbol="WLD", name="World ETF", quantity=60, value=9000, cost=7800, gain=1200,
                              gain_ratio=0.1538, weight=0.64, currency="EUR", as_of=date(2026, 12, 9)),
                   C.Position(symbol="EUS", name="Europe small caps", quantity=40, value=2400, cost=2700,
                              gain=-300, gain_ratio=-0.1111, weight=0.17, currency="EUR", as_of=AS_OF)],
        returns=C.Returns(period="1Y", twr=0.071, twr_annualised=0.071, mwr_annualised=0.052, source="computed",
                          unrealised_gain=900, realised_gain=120, dividends=85, fees=14,
                          notes=["The money-weighted rate counts when you added money."]),
        lots=[], movements=[C.Movement(id="m1", date=date(2026, 11, 3), type="BUY", symbol="WLD", quantity=5,
                                       price=148.2, amount=741, fee=1, note="Monthly purchase"),
                            C.Movement(id="m2", date=date(2026, 9, 18), type="DIVIDEND", symbol="WLD", amount=38),
                            C.Movement(id="m3", date=date(2026, 10, 15), type="SELL", symbol="EUS", quantity=3, price=61.5, amount=184.5, fee=1),
                            C.Movement(id="m4", date=date(2026, 10, 1), type="DEPOSIT", amount=500),
                            C.Movement(id="m5", date=date(2026, 8, 31), type="FEE", amount=4.5),
                            C.Movement(id="m6", date=date(2026, 7, 1), type="INTEREST", amount=2.1),
                            C.Movement(id="m7", date=date(2026, 6, 12), type="TRANSFER", symbol="WLD", quantity=10, amount=1450),
                            C.Movement(id="m8", date=date(2026, 5, 20), type="WRAPPER_CHANGE", amount=0)],
        dividends=[C.Dividend(date=date(2026, 9, 18), symbol="WLD", amount=38),
                   C.Dividend(date=date(2026, 3, 20), symbol="WLD", amount=47)])


def _txn(i: str, d: date, amount: float, desc: str, cat: str, typ: str, merchant: str = "") -> C.Transaction:
    return C.Transaction(id=i, date=d, amount=amount, description=desc, merchant=merchant or desc, category=cat,
                         type=typ, account_id="acc-alice", account_name="Current account")  # type: ignore[arg-type]


def _bank() -> C.BankAccount:
    d1, d2 = date(2026, 12, 8), date(2026, 12, 1)
    return C.BankAccount(
        meta=_meta(), account_id="acc-alice", account_name="Current account", balance=2400, basis=_basis("Example bank feed"),
        days=[C.DayGroup(date=d1, total=-62.4, items=[_txn("t1", d1, -48.9, "Supermarket", "Groceries", "expense"),
                                                      _txn("t2", d1, -13.5, "Streaming service", "Subscriptions", "expense")]),
              C.DayGroup(date=d2, total=2500, items=[_txn("t3", d2, 2500, "Salary", "Income", "income")])],
        count=3, matched=3, total_in=2500, total_out=62.4, categories=["Groceries", "Income", "Subscriptions"])


def _months() -> list:
    rows = [("2026-07", 2500, 1900, 400), ("2026-08", 2500, 2100, 400), ("2026-09", 2500, 1800, 400),
            ("2026-10", 2500, 1950, 400), ("2026-11", 2500, 2050, 400), ("2026-12", 2500, 1700, 400)]
    return [C.MonthFlow(month=m, income=i, expenses=e, net=i - e - v, invested=v, savings_ratio=round((i - e) / i, 4),
                        count=40 + k) for k, (m, i, e, v) in enumerate(rows)]


def _cashflow() -> C.Cashflow:
    return C.Cashflow(meta=_meta(), start=date(2026, 7, 1), end=date(2026, 12, 31), months=_months(), income=15000,
                      expenses=11500, invested=2400, average_income=2500, average_expenses=1916.67, basis=_basis("Example bank feed"))


def _cats() -> list:
    return [C.CategorySpend(category="Housing", amount=900, ratio=0.4737, previous=900, change_ratio=0.0,
                            trend=[900, 900, 900, 900, 900, 900]),
            C.CategorySpend(category="Groceries", amount=520, ratio=0.2737, previous=480, change_ratio=0.0833,
                            trend=[470, 500, 450, 480, 480, 520]),
            C.CategorySpend(category="Leisure", amount=280, ratio=0.1474, previous=350, change_ratio=-0.2,
                            trend=[300, 320, 260, 340, 350, 280]),
            C.CategorySpend(category="Subscriptions", amount=200, ratio=0.1053, previous=200, change_ratio=0.0,
                            trend=[180, 190, 200, 200, 200, 200])]


def _categories() -> C.Categories:
    return C.Categories(meta=_meta(), start=date(2026, 12, 1), end=date(2026, 12, 31), total=1900, previous_total=1930,
                        categories=_cats(), basis=_basis("Example bank feed"))


def _sankey() -> C.Sankey:
    nodes = [C.SankeyNode(id="income", label="Income", kind="income"), C.SankeyNode(id="hub", label="Cash flow", kind="hub"),
             C.SankeyNode(id="housing", label="Housing", kind="expense"), C.SankeyNode(id="groceries", label="Groceries", kind="expense"),
             C.SankeyNode(id="invested", label="Invested", kind="invested"), C.SankeyNode(id="savings", label="Savings", kind="savings")]
    links = [C.SankeyLink(source="income", target="hub", value=2500), C.SankeyLink(source="hub", target="housing", value=900),
             C.SankeyLink(source="hub", target="groceries", value=520), C.SankeyLink(source="hub", target="invested", value=400),
             C.SankeyLink(source="hub", target="savings", value=680)]
    return C.Sankey(meta=_meta(), start=date(2026, 12, 1), end=date(2026, 12, 31), nodes=nodes, links=links, income=2500,
                    outflow=1820, basis=_basis("Example bank feed"))


def _recurring() -> C.Recurring:
    return C.Recurring(meta=_meta(), yearly_active=1260, items=[
        C.RecurringItem(merchant="Streaming service", category="Subscriptions", cadence="monthly", amount=13.5, fixed=True,
                        yearly=162, count=18, last=date(2026, 12, 8), next=date(2027, 1, 8)),
        C.RecurringItem(merchant="Gym", category="Leisure", cadence="monthly", amount=17.5, fixed=True, yearly=210, count=24,
                        last=date(2026, 12, 2), next=date(2027, 1, 2), joint=True, total_amount=35, total_yearly=420, share_percent=50),
        C.RecurringItem(merchant="Old magazine", category="Subscriptions", cadence="yearly", amount=60, fixed=True,
                        yearly=60, count=3, last=date(2025, 5, 4), active=False)])


def _budget() -> C.Budget:
    return C.Budget(meta=_meta(), month="2026-12", money_in=2500, money_out=1900, recurring=48.5, savings=600,
                    savings_ratio=0.24, envelopes=[], categories=_cats(), basis=_basis("Example bank feed"))


def _overview() -> C.Overview:
    return C.Overview(meta=_meta(), net_worth=_net_worth(), goals=_goals().goals, attention=_attention().cards,
                      movers=_movers())


def status_example() -> Dict[str, Any]:
    return {"enabled": True, "contract_version": C.CONTRACT_VERSION, "provider": "example",
            "capabilities": _caps(), "periods": list(C.PERIODS), "reason": None}


def examples() -> Dict[str, Any]:
    """File stem → JSON-able body. The stems are the route names; `status` is the one dict that is not a model."""
    models = {"net-worth": _net_worth(), "allocation": _allocation(), "accounts": _accounts(), "investment": _investment(),
              "movers": _movers(), "goals": _goals(), "bank": _bank(), "cashflow": _cashflow(), "categories": _categories(),
              "sankey": _sankey(), "recurring": _recurring(), "budget": _budget(), "attention": _attention(),
              "overview": _overview()}
    out: Dict[str, Any] = {k: m.model_dump(mode="json") for k, m in models.items()}
    out["status"] = status_example()
    return dict(sorted(out.items()))


def render(body: Any) -> str:
    return json.dumps(body, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for name, body in examples().items():
        (dest / f"{name}.json").write_text(render(body), encoding="utf-8")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", type=Path, required=True)
    write(ap.parse_args().write)
