# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.6: performance inputs and the calls into view/engine.py (invented data, closed forms where they exist)."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import perf_inputs as P
from finance_agent.native.portfolio import valuation as V
from finance_agent.native.portfolio.types import SnapshotDay, ValueStatus, dec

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


def _gap_series(_unused):
    """10 000 held in one fund, a 100 000 deposit on 2026-01-10 while the fund has no price, +2% by the next price on 2026-01-14."""
    acts = [act(1, "2026-01-01", "DEPOSIT", amount=10000, currency="EUR"),
            act(2, "2026-01-01", "BUY", instrument="TST1", quantity=100, amount=10000, currency="EUR"),
            act(3, "2026-01-10", "DEPOSIT", amount=100000, currency="EUR"),
            act(4, "2026-01-10", "BUY", instrument="TST1", quantity=1000, amount=100000, currency="EUR")]
    return acts


def test_a_deposit_across_a_missing_price_gap_is_not_performance():
    acts = _gap_series(None)
    # the price exists on day 1, is missing from the 2nd to the 9th (a short price window makes the days MISSING in the valuation)
    s = scope(acts, [price("TST1", "2026-01-01", "100"), price("TST1", "2026-01-14", "102")], end=D("2026-01-14"))
    assert any(x.status.value == "stale" for x in s) or any(not x.complete for x in s)
    twr, chain = P.time_weighted(s)
    assert twr == pytest.approx(0.02, abs=1e-9)                                                  # +2%, not +22%
    assert chain.quality == "estimated" and "gap_linked" in chain.notes


def test_missing_days_neutralise_their_flow_at_the_start_of_the_gap():
    val = lambda day, v, flow, st: SnapshotDay("A", D(day), {}, Decimal(0), Decimal(v), Decimal(v), Decimal(0), Decimal(flow), st)   # noqa: E731
    series = [val("2026-01-01", 10000, 0, ValueStatus.FRESH),
              val("2026-01-02", 0, 100000, ValueStatus.MISSING),           # the value is understated (the position is left out) and the 100 000 deposit lands here
              val("2026-01-03", 0, 0, ValueStatus.MISSING),
              val("2026-01-04", 112200, 0, ValueStatus.FRESH)]
    twr, chain = P.time_weighted(series)
    assert twr == pytest.approx(112200 / 110000 - 1) and chain.dropped == 2                    # +2.0% on the enlarged base
    # withdrawals behave the same way
    series[1] = val("2026-01-02", 0, -5000, ValueStatus.MISSING)
    series[3] = val("2026-01-04", 5100, 0, ValueStatus.FRESH)
    assert P.time_weighted(series)[0] == pytest.approx(5100 / 5000 - 1)


def test_one_old_manual_price_does_not_drop_every_day():
    acts = [act(1, "2026-01-01", "DEPOSIT", amount=2000, currency="EUR"),
            act(2, "2026-01-01", "BUY", instrument="PENS", quantity=10, amount=1000, currency="EUR"),
            act(3, "2026-01-01", "BUY", instrument="TST1", quantity=10, amount=1000, currency="EUR")]
    prices = [price("PENS", "2026-01-01", "100")] + [price("TST1", f"2026-01-{d:02d}", str(100 + d)) for d in range(1, 31)]
    s = scope(acts, prices, end=D("2026-01-30"))
    assert sum(1 for x in s if x.complete) < len(s) - 10                                         # the pension price is stale for most of the month
    chain = P.chain_points(s)
    assert len(chain.points) == len(s) and chain.dropped == 0 and chain.quality == "estimated" and "stale_price_carried" in chain.notes
    assert P.time_weighted(s)[0] == pytest.approx((1000 + 1300) / (1000 + 1010) - 1)               # computed over the whole month, not None


def test_a_flow_inside_a_stale_period_is_neutralised_on_its_own_day():
    acts = [act(1, "2026-01-01", "DEPOSIT", amount=10000, currency="EUR"),
            act(2, "2026-01-01", "BUY", instrument="TST1", quantity=100, amount=10000, currency="EUR"),
            act(3, "2026-01-10", "DEPOSIT", amount=100000, currency="EUR")]
    s = scope(acts, [price("TST1", "2026-01-01", "100"), price("TST1", "2026-01-14", "102")], end=D("2026-01-14"))
    twr, chain = P.time_weighted(s)
    assert twr == pytest.approx(200 / 110000)                                                    # the 100 000 of cash earns nothing: the fund's +200 on a 110 000 portfolio


def test_flow_at_start_of_day_agrees_with_the_engine_on_small_flows_and_parts_on_a_large_one():
    def day(d, total, flow):
        return SnapshotDay(account_id="A", day=D(d), cash={}, cash_value=Decimal(0), positions_value=Decimal(total), total_value=Decimal(total),
                           net_contribution=Decimal(0), flow=Decimal(flow), status=ValueStatus.FRESH)
    # opening 80, then a purchase of 137 that closes the same day worth 136.5 (below cost), then flat
    s = [day("2026-01-01", 80, 80), day("2026-01-02", 216.5, 137), day("2026-01-03", 216.5, 0)]
    end_of_day, _ = P.time_weighted(s)
    start_of_day = P.time_weighted_flow_at_start(s)
    assert end_of_day == pytest.approx((216.5 - 137) / 80 - 1)
    assert start_of_day == pytest.approx(216.5 / (80 + 137) - 1)
    assert start_of_day - end_of_day > 0.002                       # the loss lands on the small base in one convention only
    # a small flow: the two agree within a hair
    t = [day("2026-01-01", 1000, 1000), day("2026-01-02", 1011, 10), day("2026-01-03", 1021, 0)]
    assert P.time_weighted(t)[0] == pytest.approx(P.time_weighted_flow_at_start(t), abs=2e-4)
    assert P.time_weighted_flow_at_start(s[:1]) is None
