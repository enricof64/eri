# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.6: performance inputs and the calls into view/engine.py (invented data, closed forms where they exist)."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import perf_inputs as P
from finance_agent.native.portfolio import valuation as V
from finance_agent.native.portfolio.types import dec

from test_portfolio_engine_support import D, act, config, price

TODAY = D("2026-06-30")


def scope(acts, prices, end=TODAY, account="A", **kw):
    r = L.replay(acts, config(**kw))
    return V.daily_series(r, account, V.InMemoryPrices(prices), end=end)


def test_flat_portfolio_twr_is_zero_even_with_flows():
    s = scope([act(1, "2026-01-02", "DEPOSIT", amount=1000, currency="EUR"),
               act(2, "2026-02-03", "DEPOSIT", amount=500, currency="EUR"),
               act(3, "2026-03-04", "WITHDRAWAL", amount=300, currency="EUR")], [])
    twr, chain = P.time_weighted(s)
    assert twr == pytest.approx(0.0, abs=1e-12) and chain.quality == "exact"


def test_dividend_is_return_not_flow_and_fee_is_cost():
    acts = [act(1, "2026-01-02", "DEPOSIT", amount=1000, currency="EUR"),
            act(2, "2026-01-03", "DIVIDEND", amount=50, currency="EUR"),
            act(3, "2026-01-04", "FEE", amount=10, currency="EUR")]
    s = scope(acts, [], end=D("2026-01-05"))
    assert [x.flow for x in s] == [1000, 0, 0, 0]
    twr, _ = P.time_weighted(s)
    assert twr == pytest.approx((1050 / 1000) * (1040 / 1050) - 1)


def test_xirr_of_one_deposit_matches_the_closed_form():
    # 1000 deposited, value 1100 after 200 days: (1100/1000)^(365/200) - 1
    s = scope([act(1, "2026-01-01", "DEPOSIT", amount=1000, currency="EUR"),
               act(2, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=1000, currency="EUR")],
              [price("TST1", "2026-01-01", "100"), price("TST1", "2026-07-20", "110")], end=D("2026-07-20"))
    xirr, dietz = P.money_weighted(s, D("2026-01-01"), D("2026-07-20"))
    days = (D("2026-07-20") - D("2026-01-01")).days
    assert days == 200
    assert xirr == pytest.approx(1.1 ** (365 / 200) - 1, abs=1e-6)
    assert dietz == pytest.approx(0.1, abs=1e-9)


def test_under_thirty_days_the_money_weighted_rate_is_not_annualised():
    s = scope([act(1, "2026-01-01", "DEPOSIT", amount=1000, currency="EUR"),
               act(2, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=1000, currency="EUR")],
              [price("TST1", "2026-01-01", "100"), price("TST1", "2026-01-11", "101")], end=D("2026-01-11"))
    p = P.performance(s, "ALL", D("2026-01-11"))
    assert p.mwr_annualised is None and p.twr_annualised is None and p.twr == pytest.approx(0.01)
    assert p.modified_dietz == pytest.approx(0.01)


def test_split_day_is_never_a_return():
    acts = [act(1, "2026-01-01", "DEPOSIT", amount=1000, currency="EUR"),
            act(2, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=1000, currency="EUR"),
            act(3, "2026-01-10", "SPLIT", instrument="TST1", split_ratio=2)]
    prices = [price("TST1", f"2026-01-{d:02d}", "100") for d in range(1, 10)] + [price("TST1", f"2026-01-{d:02d}", "50") for d in range(10, 13)]
    twr, chain = P.time_weighted(scope(acts, prices, end=D("2026-01-12")))
    assert twr == pytest.approx(0.0, abs=1e-12) and chain.quality == "exact"


def test_gap_in_prices_links_the_chain_and_marks_estimate():
    acts = [act(1, "2026-01-01", "DEPOSIT", amount=1000, currency="EUR"),
            act(2, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=1000, currency="EUR")]
    prices = [price("TST1", "2026-01-01", "100"), price("TST1", "2026-01-20", "110")]
    s = scope(acts, prices, end=D("2026-01-20"))
    assert any(not x.complete for x in s)
    twr, chain = P.time_weighted(s)
    assert chain.quality == "estimated" and "gap_linked" in chain.notes and twr == pytest.approx(0.1)


def test_negative_cash_and_short_are_computed_and_named():
    acts = [act(1, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
            act(2, "2026-01-01", "SELL", instrument="TST2", quantity=1, amount=10, currency="EUR", subtype="short")]
    s = scope(acts, [price("TST1", "2026-01-01", "10"), price("TST2", "2026-01-01", "10")], end=D("2026-01-01"))
    p = P.chain_points(s)
    assert set(p.notes) == {"negative_cash", "short_position"}


def test_periods_start_from_engine_and_all_at_first_activity():
    s = scope([act(1, "2026-03-15", "DEPOSIT", amount=1000, currency="EUR")], [])
    ps = P.all_periods(s, TODAY)
    assert ps["ALL"].start == D("2026-03-15") and ps["1Y"].start == D("2026-03-15")   # clamped to the first day
    assert ps["1M"].start == D("2026-05-30") and ps["YTD"].start == D("2026-03-15")


def test_group_return_is_computed_on_merged_flows_not_averaged():
    a = scope([act(1, "2026-01-01", "DEPOSIT", amount=1000, currency="EUR"),
               act(2, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=1000, currency="EUR")],
              [price("TST1", "2026-01-01", "100"), price("TST1", "2026-01-03", "110")], end=D("2026-01-03"))
    b = scope([act(3, "2026-01-01", "DEPOSIT", amount=9000, currency="EUR", account="B")], [], end=D("2026-01-03"), account="B")
    merged = V.merge_snapshots([a, b])
    twr, _ = P.time_weighted(merged)
    assert twr == pytest.approx(100 / 10000)           # not (10% + 0%) / 2


def test_benchmark_comparison_difference_label_and_gaps():
    prices = V.InMemoryPrices([price("BM1", f"2026-01-{d:02d}", str(100 + d)) for d in range(1, 31)])
    c = P.compare_benchmark(0.05, prices, "BM1", D("2026-01-01"), D("2026-01-31"))
    assert c.status == "ok" and c.benchmark_return == pytest.approx(130 / 101 - 1)
    assert c.excess == pytest.approx(0.05 - c.benchmark_return) and "not total return" in c.label
    sparse = V.InMemoryPrices([price("BM1", "2026-01-01", "100"), price("BM1", "2026-01-31", "110")])
    assert P.compare_benchmark(0.05, sparse, "BM1", D("2026-01-01"), D("2026-01-31")).status == "gap"
    assert P.compare_benchmark(0.05, V.InMemoryPrices(), "BM1", D("2026-01-01"), D("2026-01-31")).status == "no_prices"
    assert P.compare_benchmark(None, prices, "BM1", D("2026-01-01"), D("2026-01-31")).status == "no_twr"
    assert P.compare_benchmark(0.05, prices, "BM1", D("2026-01-01"), D("2026-01-31"), adjusted=False).label.startswith("price")


def test_no_rows_no_performance():
    assert P.performance([], "ALL", TODAY) is None
