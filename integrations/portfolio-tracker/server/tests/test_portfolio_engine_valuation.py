# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.5 / 942.7: price selection, FX gap rule, daily series, scopes, allocation edge cases (invented data)."""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import valuation as V
from finance_agent.native.portfolio.types import FxPoint, PriceKind, PositionDay, ValueStatus, dec

from test_portfolio_engine_support import D, act, config, price

BUY = act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR")


def test_manual_quote_beats_provider_quote_of_the_same_day():
    p = V.InMemoryPrices([price("TST1", "2026-03-02", "10"), price("TST1", "2026-03-02", "11", kind=PriceKind.MANUAL)])
    sel = V.select_price(p, "TST1", D("2026-03-02"))
    assert (sel.point.close, sel.status) == (11, ValueStatus.MANUAL) and "manual_price" in sel.flags


def test_a_later_manual_quote_is_the_latest_price():
    p = V.InMemoryPrices([price("TST1", "2026-03-02", "10"), price("TST1", "2026-03-04", "12", kind=PriceKind.MANUAL)])
    sel = V.select_price(p, "TST1", D("2026-03-06"))
    assert (sel.point.close, sel.status) == (12, ValueStatus.CARRIED)


def test_adjusted_prices_are_refused_not_mixed():
    p = V.InMemoryPrices([price("TST1", "2026-03-02", "10", adjusted=True)])
    sel = V.select_price(p, "TST1", D("2026-03-02"))
    assert sel.point is None and sel.status == ValueStatus.MISSING and sel.flags == ("adjusted_mix",)
    assert V.select_price(p, "TST1", D("2026-03-02"), adjusted=True).status == ValueStatus.FRESH


def test_stale_window_is_a_parameter():
    p = V.InMemoryPrices([price("TST1", "2026-03-02", "10")])
    assert V.select_price(p, "TST1", D("2026-03-04"), stale_days=1).status == ValueStatus.STALE
    assert V.select_price(p, "TST1", D("2026-03-04"), stale_days=2).status == ValueStatus.CARRIED


def test_fx_tie_goes_to_the_earlier_day_and_inverse_is_used():
    fx = V.InMemoryFx([FxPoint("EUR", "USD", D("2026-03-02"), dec("1.25")), FxPoint("EUR", "USD", D("2026-03-06"), dec("1.6"))])
    assert V.fx_rate(fx, "EUR", "USD", D("2026-03-04")).rate == dec("1.25")
    assert V.fx_rate(fx, "USD", "EUR", D("2026-03-06")).rate == dec("0.625")
    assert V.convert(fx, dec(100), "USD", "EUR", D("2026-03-06")) == 62.5
    assert V.convert(None, dec(100), "USD", "EUR", D("2026-03-06")) is None
    assert V.convert(None, dec(100), "EUR", "EUR", D("2026-03-06")) == 100


def test_unconvertible_cash_is_flagged_and_left_out_of_the_total():
    r = L.replay([act(1, "2026-03-02", "DEPOSIT", amount=100, currency="USD"),
                  act(2, "2026-03-02", "DEPOSIT", amount=50, currency="EUR")], config())
    (snap,) = V.daily_series(r, "A", V.InMemoryPrices(), V.InMemoryFx())
    assert snap.total_value == 50 and snap.excluded == 1 and snap.status == ValueStatus.MISSING
    assert "cash_fx_missing" in snap.flags


def test_series_is_dense_and_flow_lands_at_end_of_day():
    r = L.replay([act(1, "2026-03-02", "DEPOSIT", amount=1000, currency="EUR"),
                  act(2, "2026-03-05", "DEPOSIT", amount=500, currency="EUR")], config())
    s = V.daily_series(r, "A", V.InMemoryPrices(), end=D("2026-03-06"))
    assert [x.day for x in s] == [D("2026-03-02") + timedelta(days=i) for i in range(5)]
    assert [x.flow for x in s] == [1000, 0, 0, 500, 0] and [x.net_contribution for x in s] == [1000, 1000, 1000, 1500, 1500]
    assert [x.total_value for x in s] == [1000, 1000, 1000, 1500, 1500]


def test_in_kind_flow_is_valued_at_market_then_at_cost():
    acts = [act(1, "2026-03-02", "TRANSFER_IN", instrument="TST1", quantity=10, amount=100, currency="EUR")]
    r = L.replay(acts, config())
    s = V.daily_series(r, "A", V.InMemoryPrices([price("TST1", "2026-03-02", "13")]))
    assert s[0].flow == 130
    s = V.daily_series(r, "A", V.InMemoryPrices())
    assert s[0].flow == 100 and "flow_at_cost" in s[0].flags


def test_internal_transfer_is_invisible_in_the_merged_scope_but_not_in_one_account():
    acts = [act(1, "2026-03-02", "DEPOSIT", amount=1000, currency="EUR"),
            act(2, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
            act(3, "2026-03-09", "TRANSFER_OUT", instrument="TST1", quantity=10, flow="internal", pair_id="P1", currency="EUR"),
            act(4, "2026-03-09", "TRANSFER_IN", instrument="TST1", quantity=10, flow="internal", pair_id="P1", account="B", currency="EUR")]
    r = L.replay(acts, config())
    prices = V.InMemoryPrices([price("TST1", d, "10") for d in ("2026-03-02", "2026-03-09")])
    a = V.daily_series(r, "A", prices, end=D("2026-03-09"))
    b = V.daily_series(r, "B", prices, end=D("2026-03-09"))
    merged = V.merge_snapshots([a, b])
    assert a[-1].total_value == 900 and b[-1].total_value == 100
    assert [m.total_value for m in merged][-1] == 1000 and all(m.flow == 0 for m in merged[1:])
    assert merged[0].flow == 1000


def test_positions_closed_are_not_valued():
    r = L.replay([BUY, act(2, "2026-03-03", "SELL", instrument="TST1", quantity=10, amount=120, currency="EUR")], config())
    assert V.value_positions(r, "A", D("2026-03-04"), V.InMemoryPrices()) == []


def test_unrealised_ratio_none_without_cost():
    p = PositionDay("A", "TST1", D("2026-03-02"), dec(10), dec(0), dec(0), "EUR", dec(100), dec(100), ValueStatus.FRESH)
    (g,) = V.unrealised([p])
    assert g.gain == 100 and g.gain_ratio is None


def classes():
    return {"TST1": V.Classification("T1", "equity", "equity", regions={"EU": dec("0.5"), "US": dec("0.3")}),
            "TST2": V.Classification("T2", "etf", "equity", regions={"EU": dec("0.8"), "US": dec("0.8")})}


def pos(inst, value, ccy="EUR"):
    return PositionDay("A", inst, D("2026-03-02"), dec(1), dec(0), None, ccy, dec(value), dec(value), ValueStatus.FRESH)


def test_partial_weights_leave_unclassified_and_overweight_is_scaled():
    got = V.allocate([pos("TST1", 100), pos("TST2", 100)], classes(), "region")
    ratios = {s["key"]: s["ratio"] for s in got.slices}
    assert ratios["EU"] == pytest.approx((50 + 50) / 200) and ratios["US"] == pytest.approx((30 + 50) / 200)
    assert ratios["unclassified"] == pytest.approx(20 / 200)
    assert sum(ratios.values()) == pytest.approx(1.0)
    assert got.coverage_ratio == pytest.approx(180 / 200)


def test_allocation_cash_and_unclassified_instrument():
    got = V.allocate([pos("TSTX", 100)], {}, "class", cash_base={"EUR": dec(100)})
    assert {s["key"] for s in got.slices} == {"unclassified", "cash"} and got.coverage_ratio == pytest.approx(0.5)
    assert V.allocate([pos("TSTX", 100)], {}, "region", cash_base={"EUR": dec(100)}).total == 100   # cash stays out of region
    with pytest.raises(ValueError):
        V.allocate([], {}, "country")


def test_short_and_unvalued_positions_are_left_out_of_allocation():
    short = PositionDay("A", "TST9", D("2026-03-02"), dec(-1), dec(-5), dec(-5), "EUR", dec(-10), dec(-10), ValueStatus.FRESH)
    missing = PositionDay("A", "TST8", D("2026-03-02"), dec(1), dec(5), dec(5), "EUR", None, None, ValueStatus.MISSING)
    assert V.allocate([short, missing, pos("TST1", 50)], classes(), "asset").slices[0]["key"] == "TST1"
