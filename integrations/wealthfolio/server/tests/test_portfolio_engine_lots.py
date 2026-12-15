# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.3.3 / 942.4: lots, same-day order, fees, fingerprints, corrections, refusals (hand-worked, invented data)."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio.types import (ActivityType as T, CostMethod, FINGERPRINT_VERSION, dec, fingerprint,
                                                  with_fingerprints)

from test_portfolio_engine_support import act, config, price

Z = Decimal(0)


def run(acts, **kw):
    return L.replay(acts, config(**kw))


def test_float_money_is_refused():
    with pytest.raises(TypeError):
        dec(0.1)


def test_buy_fee_is_capitalised_and_not_charged_twice():
    # 10 @ 10 + fee 1: cash out 101 (amount absent -> derived), lot cost 101
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, unit_price=10, fee=1, currency="EUR")])
    (lot,) = r.open_lots()
    assert lot.cost_total == 101 and lot.fee_capitalised == 1 and lot.unit_cost == Decimal("10.1")
    assert r.state_at("A", date(2026, 3, 2)).cash["EUR"] == -101
    # with an explicit amount the fee only explains it: cash = amount
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, unit_price=10, fee=1, amount=101, currency="EUR")])
    assert r.state_at("A", date(2026, 3, 2)).cash["EUR"] == -101
    assert r.fees_total()["fee"] == 1


def test_sale_fee_and_tax_reduce_proceeds_once():
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
             act(2, "2026-03-09", "SELL", instrument="TST1", quantity=10, unit_price=12, fee=2, tax=3, currency="EUR")])
    assert r.realised().realised_base == 120 - 5 - 100
    assert r.state_at("A", date(2026, 3, 9)).cash["EUR"] == -100 + 115
    assert r.fees_total() == {"fee": 2, "tax": 3, "unconverted": 0}


def test_same_day_order_is_fixed_and_independent_of_input_order():
    # sell and buy on the same day: the buy is applied first (rank), so the sale can use it
    acts = [act(1, "2026-03-02", "BUY", instrument="TST1", quantity=5, amount=50, currency="EUR"),
            act(3, "2026-03-09", "SELL", instrument="TST1", quantity=8, amount=96, currency="EUR"),
            act(2, "2026-03-09", "BUY", instrument="TST1", quantity=5, amount=60, currency="EUR")]
    a = run(acts)
    b = run(list(reversed(acts)))
    assert a.issues == () and a.realised() == b.realised()
    # FIFO: 5 @ 10 + 3 @ 12 = 86 -> 96 - 86
    assert a.realised().realised_base == 10
    assert [l.cost_total for l in a.open_lots()] == [24]


def test_sort_key_ranks():
    day = date(2026, 3, 2)
    order = [T.TRANSFER_IN, T.DEPOSIT, T.BUY, T.SPLIT, T.SELL, T.TRANSFER_OUT, T.WITHDRAWAL, T.FEE]
    rows = [act(i, day, t.value, instrument="TST1" if t in (T.TRANSFER_IN, T.TRANSFER_OUT, T.BUY, T.SELL, T.SPLIT) else None)
            for i, t in enumerate(reversed(order))]
    assert [a.type for a in sorted(rows, key=L.sort_key)] == order


def test_supersede_and_void():
    a = act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR")
    fix = act(2, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=90, supersedes="1", currency="EUR")
    gone = replace(act(3, "2026-03-03", "BUY", instrument="TST1", quantity=1, amount=5, currency="EUR"), voided=True)
    assert [x.id for x in L.effective([a, fix, gone])] == ["2"]
    assert run([a, fix, gone]).open_lots()[0].cost_total == 90


def test_oversold_is_refused_whole_and_reported():
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=5, amount=50, currency="EUR"),
             act(2, "2026-03-03", "SELL", instrument="TST1", quantity=6, amount=70, currency="EUR")])
    assert [i.code for i in r.issues] == [L.OVERSOLD]
    assert r.open_lots()[0].quantity_open == 5
    assert r.state_at("A", date(2026, 3, 3)).cash["EUR"] == -50


def test_partial_short_cover_and_flip():
    r = run([act(1, "2026-03-02", "SELL", instrument="TST1", quantity=10, amount=200, currency="EUR", subtype="short"),
             act(2, "2026-03-09", "BUY", instrument="TST1", quantity=14, amount=210, currency="EUR")])
    # cover 10 of 14: pay 150 -> +50; 4 units open long at cost 60
    assert r.realised().realised_base == 50
    (lot,) = r.open_lots()
    assert (lot.quantity_open, lot.cost_total, lot.side.value) == (4, 60, "long")


def test_short_shows_negative_quantity_in_state():
    r = run([act(1, "2026-03-02", "SELL", instrument="TST1", quantity=3, amount=30, currency="EUR", subtype="short")])
    ps = r.state_at("A", date(2026, 3, 2)).positions["TST1"]
    assert ps.quantity == -3 and ps.cost_total == -30


def test_split_reverse_and_fraction_dust():
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=7, amount=70, currency="EUR"),
             act(2, "2026-03-09", "SPLIT", instrument="TST1", split_ratio="0.1")])
    (lot,) = r.open_lots()
    assert lot.quantity_open == Decimal("0.7") and lot.cost_total == 70 and lot.unit_cost == 100


def test_split_leaves_value_and_cost_unchanged_on_every_method():
    for m in CostMethod:
        r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
                 act(2, "2026-03-09", "BUY", instrument="TST1", quantity=10, amount=300, currency="EUR"),
                 act(3, "2026-03-16", "SPLIT", instrument="TST1", split_ratio=3)], method=m.value)
        assert sum(l.quantity_open for l in r.open_lots()) == 60
        assert sum(l.cost_total for l in r.open_lots()) == 400


def test_external_transfer_in_uses_quote_when_no_declared_cost():
    from finance_agent.native.portfolio.valuation import InMemoryPrices
    prices = InMemoryPrices([price("TST1", "2026-03-02", "9")])
    r = run([act(1, "2026-03-03", "TRANSFER_IN", instrument="TST1", quantity=10, currency="EUR")], prices=prices)
    assert r.open_lots()[0].cost_total == 90 and r.issues == ()
    r = run([act(1, "2026-03-03", "TRANSFER_IN", instrument="TST1", quantity=10, currency="EUR")])
    assert [i.code for i in r.issues] == [L.NO_QUOTE] and r.open_lots()[0].cost_total == 0


def test_internal_transfer_without_counterpart_is_reported():
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=5, amount=50, currency="EUR"),
             act(2, "2026-03-03", "TRANSFER_OUT", instrument="TST1", quantity=5, flow="internal", pair_id="P9", currency="EUR")])
    assert [i.code for i in r.issues] == [L.PAIR_UNPAIRED]


def test_cash_transfer_internal_is_not_a_flow_external_is():
    r = run([act(1, "2026-03-02", "TRANSFER_IN", amount=100, currency="EUR", flow="internal"),
             act(2, "2026-03-03", "TRANSFER_IN", amount=50, currency="EUR", flow="external")])
    assert [f.activity_id for f in r.flows] == ["2"]


def test_credit_bonus_is_capital_and_rebate_is_income():
    r = run([act(1, "2026-03-02", "CREDIT", amount=20, currency="EUR", subtype="bonus"),
             act(2, "2026-03-03", "CREDIT", amount=5, currency="EUR", subtype="rebate")])
    assert [f.activity_id for f in r.flows] == ["1"]
    assert r.income_total()["credit"] == 5


def test_adjustment_templates():
    r = run([act(1, "2026-03-02", "ADJUSTMENT", subtype="open_lot", instrument="TST1", quantity=10, amount=100, currency="EUR"),
             act(2, "2026-03-09", "ADJUSTMENT", subtype="reduce_cost", instrument="TST1", amount=40, currency="EUR"),
             act(3, "2026-03-16", "ADJUSTMENT", subtype="cash", amount=-5, currency="EUR"),
             act(4, "2026-03-17", "ADJUSTMENT", subtype="nonsense", currency="EUR")])
    assert r.open_lots()[0].cost_total == 60
    assert [i.code for i in r.issues] == [L.BAD_SUBTYPE]
    assert [f.kind for f in r.flows] == ["in_kind", "cash"]


def test_alt_figure_equals_realised_under_the_average_method():
    r = run([act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
             act(2, "2026-03-09", "BUY", instrument="TST1", quantity=10, amount=300, currency="EUR"),
             act(3, "2026-03-16", "SELL", instrument="TST1", quantity=5, amount=130, currency="EUR")], method="average")
    t = r.realised()
    assert t.realised_base == t.realised_alt_base == 130 - 100


def test_no_lookahead_replay_until():
    acts = [act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
            act(2, "2026-03-09", "SELL", instrument="TST1", quantity=10, amount=150, currency="EUR")]
    assert L.replay(acts, config(), until=date(2026, 3, 8)).realised().realised_base == 0
    assert L.replay(acts, config()).realised().realised_base == 50


def test_incremental_equals_replay_and_regression_is_refused():
    acts = [act(1, "2026-03-02", "BUY", instrument="TST1", quantity=10, amount=100, currency="EUR"),
            act(2, "2026-03-09", "BUY", instrument="TST1", quantity=10, amount=200, currency="EUR"),
            act(3, "2026-03-16", "SELL", instrument="TST1", quantity=12, amount=300, currency="EUR")]
    led = L.Ledger(config())
    for a in acts:
        led.apply_batch([a])
    inc, full = led.result(), L.replay(acts, config())
    assert inc.all_lots == full.all_lots and inc.disposals[0].realised == full.disposals[0].realised
    with pytest.raises(ValueError):
        led.apply(acts[0])


def test_fingerprint_is_stable_canonical_and_versioned():
    a = act(1, "2026-03-02", "BUY", instrument="TST1", quantity="1.0", unit_price=5, amount="5.00", currency="eur")
    b = act(99, "2026-03-02", "BUY", instrument="TST1", quantity=1, unit_price="5.000", amount=5, currency="EUR", source="other")
    assert fingerprint(a) == fingerprint(b)
    assert fingerprint(a) != fingerprint(replace(a, quantity=dec(2)))
    assert fingerprint(a) != fingerprint(a, rank=1)
    with pytest.raises(ValueError):
        fingerprint(a, version=FINGERPRINT_VERSION + 1)


def test_two_identical_same_day_trades_stay_two_and_reimport_adds_nothing():
    rows = [act(i, "2026-03-02", "BUY", instrument="TST1", quantity=1, amount=5, currency="EUR") for i in (1, 2)]
    first = with_fingerprints(rows)
    assert len({a.fingerprint for a in first}) == 2
    again = with_fingerprints([act(i + 10, "2026-03-02", "BUY", instrument="TST1", quantity=1, amount=5, currency="EUR") for i in (1, 2)])
    assert {a.fingerprint for a in first} == {a.fingerprint for a in again}
    # an overlapping statement shares the common rows only
    overlap = with_fingerprints(rows + [act(3, "2026-03-03", "BUY", instrument="TST1", quantity=1, amount=6, currency="EUR")])
    assert len({a.fingerprint for a in overlap} - {a.fingerprint for a in first}) == 1
