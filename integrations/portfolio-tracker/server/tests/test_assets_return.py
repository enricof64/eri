# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.13: acquisition breakdown, dated lines, and the return of a property over its whole holding. Invented figures."""
from datetime import date

import pytest
from assets_support import apply, make_asset, make_ctx, mtx, run

from finance_agent.assets import calc, model as M
from finance_agent.assets.ops_assets import ASSET_OPS
from finance_agent.plan.opsbase import OpError


def test_acquisition_sums_price_fees_and_priced_lines_and_names_the_unpriced_one():
    a = calc.acquisition(200000.0, None, [{"kind": "notary", "amount": 3000.0}, {"kind": "furniture", "amount": None}])
    assert a.total == 203000.0 and a.lines_total == 3000.0 and a.missing == ["furniture"] and a.complete is False
    b = calc.acquisition(200000.0, 500.0, [{"kind": "notary", "amount": 3000.0}])         # no agency line at all: the cost does not exist
    assert b.total == 203500.0 and b.complete is True and b.missing == []
    assert calc.acquisition(None, None, [{"kind": "notary", "amount": 3000.0}]).total is None   # no price: no total, never a guess


def test_clean_purchase_accepts_lines_and_refuses_the_rest():
    out = M.clean_purchase({"price": "200000", "date": "2020-03-01", "lines": [{"kind": "notary", "amount": 3000}, {"kind": "furniture", "amount": None, "note": "to buy"}]})
    assert out["lines"][1] == {"kind": "furniture", "amount": None, "note": "to buy"} and out["lines"][0]["amount"] == 3000.0
    for bad in ({"lines": [{"kind": "rent", "amount": 1}]}, {"lines": [{"kind": "notary", "amount": -1}]}, {"lines": "x"}, {"lines": [{"kind": "notary", "oops": 1}]},
                {"lines": [{"kind": "other"}] * 21}):
        with pytest.raises(ValueError):
            M.clean_purchase(bad)


def test_expand_line_steps_by_month_and_stops_at_until():
    es = calc.expand_line(date(2024, 1, 31), date(2024, 5, 1), "month", 100.0, "rent", date(2024, 1, 1), date(2024, 12, 31))
    assert [e.day for e in es] == [date(2024, 1, 31), date(2024, 2, 28), date(2024, 3, 31), date(2024, 4, 30)]
    assert len(calc.expand_line(date(2024, 1, 1), None, "quarter", 5.0, "insurance", date(2024, 1, 1), date(2024, 12, 31))) == 4
    assert calc.expand_line(date(2023, 1, 1), None, None, 5.0, "other", date(2024, 1, 1), date(2024, 12, 31)) == []


def _entries():
    es = []
    for m in range(1, 13):                                  # 2023: short-term income, 300 a month
        es.append(calc.Entry(date(2023, m, 10), 300.0, "rent_short"))
    for y in (2024, 2025):                                  # then a fixed rent, 700 a month, and a condominium of 100
        for m in range(1, 13):
            es.append(calc.Entry(date(y, m, 5), 700.0, "rent"))
            es.append(calc.Entry(date(y, m, 6), 100.0, "condominium"))
    return es


def test_whole_holding_figures_are_averages_per_year_and_missing_costs_are_named():
    acq = calc.acquisition(100000.0, None, [{"kind": "notary", "amount": 5000.0}])
    r = calc.return_summary(_entries(), acq, date(2023, 1, 1), date(2025, 12, 31), False, None)
    assert r.cost_basis == 105000.0 and r.income == 3600.0 + 16800.0 and r.operating_costs == 2400.0
    assert r.years_held == pytest.approx(3.0, abs=0.01)
    assert r.avg_gross_yield == pytest.approx(20400 / 3 / 105000 * 100, abs=0.02)          # per year, NOT 19% over three years
    assert r.avg_net_yield == pytest.approx(18000 / 3 / 105000 * 100, abs=0.02)
    assert r.missing == ["property_tax", "insurance"] and any("upper bound" in w for w in r.warnings)
    assert [y.year for y in r.by_year] == [2023, 2024, 2025] and not any(y.partial for y in r.by_year)
    assert r.by_year[0].gross_yield == pytest.approx(3600 / 105000 * 100, abs=0.01) and r.by_year[0].net_yield == r.by_year[0].gross_yield   # no cost that year
    assert r.cash_invested == 105000.0 and r.payback_date is None and r.payback_progress == pytest.approx(18000 / 105000 * 100, abs=0.01)
    assert r.payback_years_remaining == pytest.approx((105000 - 18000) / (18000 / 36) / 12, abs=0.1)


def test_a_partial_first_year_is_flagged_and_not_annualised():
    r = calc.return_summary([calc.Entry(date(2025, 11, 5), 500.0, "rent"), calc.Entry(date(2025, 12, 5), 500.0, "rent")],
                            calc.acquisition(100000.0, None, []), date(2025, 11, 1), date(2025, 12, 31), False, None)
    assert r.by_year[0].partial and r.by_year[0].months == 2 and r.by_year[0].gross_yield == 1.0


def test_a_loan_without_interest_known_shows_interest_as_missing_not_zero():
    es = [calc.Entry(date(2024, m, 5), 700.0, "rent") for m in range(1, 13)] + [calc.Entry(date(2024, m, 6), 400.0, "mortgage_principal") for m in range(1, 13)]
    r = calc.return_summary(es, calc.acquisition(100000.0, None, []), date(2024, 1, 1), date(2024, 12, 31), True, 20000.0)
    y = r.by_year[0]
    assert y.interest is None and y.net_after_interest is None and y.cash_flow is None and "mortgage_interest" in y.missing
    assert r.interest is None and r.cash_on_cash is None and r.payback_progress is None
    assert any("interest is unknown" in w for w in r.warnings)
    es += [calc.Entry(date(2024, m, 6), 200.0, "mortgage_interest") for m in range(1, 13)]
    r = calc.return_summary(es, calc.acquisition(100000.0, None, []), date(2024, 1, 1), date(2024, 12, 31), True, 20000.0)
    assert r.interest == 2400.0 and r.cash_invested == 20000.0 and r.cumulative_cash_flow == 8400.0 - 2400.0 - 4800.0
    assert r.cash_on_cash == pytest.approx(1200 / 20000 * 100, abs=0.1)


def test_a_loan_without_a_down_payment_has_no_cash_invested():
    r = calc.return_summary([calc.Entry(date(2024, 1, 5), 700.0, "rent")], calc.acquisition(100000.0, None, []), date(2024, 1, 1), date(2024, 12, 31), True, None)
    assert r.cash_invested is None and r.cash_on_cash is None and any("down payment" in w for w in r.warnings)


def test_payback_is_the_first_month_the_cumulative_cash_flow_reaches_the_cash_invested():
    es = [calc.Entry(date(2024, m, 5), 1000.0, "rent") for m in range(1, 13)]
    r = calc.return_summary(es, calc.acquisition(5000.0, None, []), date(2024, 1, 1), date(2024, 12, 31), False, None)
    assert r.payback_date == date(2024, 5, 1) and r.payback_years_remaining is None
    loss = [calc.Entry(date(2024, 1, 5), 100.0, "rent"), calc.Entry(date(2024, 1, 6), 300.0, "maintenance")]
    r = calc.return_summary(loss, calc.acquisition(5000.0, None, []), date(2024, 1, 1), date(2024, 12, 31), False, None)
    assert r.payback_date is None and r.payback_years_remaining is None            # a negative net never gets a date or a projection


def test_no_purchase_date_or_price_leaves_the_whole_figures_empty_and_says_so():
    r = calc.return_summary([calc.Entry(date(2024, 1, 5), 700.0, "rent")], calc.acquisition(None, None, []), None, date(2024, 12, 31), False, None)
    assert r.avg_gross_yield is None and r.cash_on_cash is None and r.years_held is None and len(r.warnings) >= 2 and r.by_year[0].gross_yield is None


def test_the_lines_ops_store_expand_and_stay_private():
    ctx = make_ctx()
    a = run(make_asset(ctx, subtype="rental"))
    pv, done = run(apply("asset_line_set", ctx, "alice", {"asset": a.id, "section": "cost", "kind": "insurance", "amount": 240, "date": "2024-01-15", "every": "year", "note": "Nova Mutual"}))
    assert "Nova" not in pv and "insurance" in pv and done == "Line saved."
    run(apply("asset_line_set", ctx, "alice", {"asset": a.id, "section": "cost", "kind": "insurance", "amount": 240, "date": "2024-01-15", "every": "year"}))   # idempotent
    s = run(ctx.get("assets"))
    ls = run(s.lines("alice", a.id))
    assert len(ls) == 1 and ls[0].every == "year" and run(s.lines("bob", a.id)) == []
    for bad in ({"section": "cost", "kind": "rent", "amount": 1, "date": "2024-01-01"}, {"section": "income", "kind": "rent", "amount": 0, "date": "2024-01-01"},
                {"section": "income", "kind": "rent_short", "amount": 5, "date": "2024-01-01", "until": "2024-03-01"}, {"section": "cost", "kind": "other", "amount": 5}):
        with pytest.raises(OpError):
            run(apply("asset_line_set", ctx, "alice", {"asset": a.id, **bad}))
    run(apply("asset_line_set", ctx, "alice", {"asset": a.id, "delete_line": ls[0].id}))
    assert run(s.lines("alice", a.id)) == []
    with pytest.raises(OpError):
        run(apply("asset_line_set", ctx, "bob", {"asset": a.id, "section": "cost", "kind": "other", "amount": 5, "date": "2024-01-01"}))


def test_a_rule_can_match_a_bank_category():
    ctx = make_ctx(rows=[mtx("2026-03-10", -80.0, "ELECTRIC NOVA")])
    a = run(make_asset(ctx, subtype="rental"))
    pv, done = run(apply("asset_rule_set", ctx, "alice", {"asset": a.id, "category": "other", "cost_kind": "utilities"}))
    assert "1 existing" in pv and "1 movement" in done
    with pytest.raises(OpError):
        run(apply("asset_rule_set", ctx, "alice", {"asset": a.id, "cost_kind": "utilities"}))


def test_every_op_has_a_card_sentence_without_figures():
    from finance_agent.assets.ops_assets import AGENT_OPS, CARD_TEXT
    assert "asset_line_set" in ASSET_OPS and "asset_line_set" not in AGENT_OPS and not any(c.isdigit() for c in CARD_TEXT["asset_line_set"])


def test_cost_kinds_depend_on_the_use_of_the_property():
    own = run(make_asset(make_ctx(), subtype="residence_primary"))
    ctx = make_ctx()
    own = run(make_asset(ctx, subtype="residence_primary"))
    base = {"asset": own.id, "section": "cost", "amount": 100, "date": "2024-01-01"}
    for ok in ("condominium", "condominium_extraordinary", "works"):
        run(apply("asset_line_set", ctx, "alice", {**base, "kind": ok}))
    for bad in ("utilities", "insurance", "furnishing"):
        with pytest.raises(OpError):
            run(apply("asset_line_set", ctx, "alice", {**base, "kind": bad}))
    with pytest.raises(OpError):                                                       # a rule cannot bring a bill into an own-use property either
        run(apply("asset_rule_set", ctx, "alice", {"asset": own.id, "contains": "electric", "cost_kind": "utilities"}))
    let = run(make_asset(ctx, name="Studio", subtype="rental"))
    for ok in ("condominium", "works", "furnishing", "utilities", "insurance", "property_tax", "other"):
        run(apply("asset_line_set", ctx, "alice", {**base, "asset": let.id, "kind": ok}))
    with pytest.raises(OpError):                                                       # furniture in the purchase: let property only
        run(apply("asset_update", ctx, "alice", {"asset": own.id, "purchase": {"price": 5, "lines": [{"kind": "furniture", "amount": 1}]}}))
    run(apply("asset_update", ctx, "alice", {"asset": let.id, "purchase": {"price": 5, "lines": [{"kind": "furniture", "amount": 1}]}}))
    assert calc.line_kinds("rental") != calc.line_kinds("residence_primary")


def test_a_garage_is_its_own_asset_with_its_own_shares_and_costs_and_points_to_the_flat():
    ctx = make_ctx()
    flat = run(make_asset(ctx, subtype="residence_primary", value="200000", value_date="2026-01-01",
                          owners=[{"person": "alice", "share_percent": 67.97}, {"person": "bob", "share_percent": 32.03}]))
    gar = run(make_asset(ctx, name="Box", subtype="garage", value="20000", value_date="2026-01-01", attributes={"appurtenance_of": flat.id},
                         owners=[{"person": "alice", "share_percent": 50}, {"person": "bob", "share_percent": 50}], purchase={"price": 18000, "lines": [{"kind": "notary", "amount": 900}]}))
    s = run(ctx.get("assets"))
    assert gar.subtype == "garage" and gar.attributes["appurtenance_of"] == flat.id and gar.purchase["price"] == 18000
    from finance_agent.assets.service import compose
    a = compose(flat, run(s.valuations("alice", flat.id)), [], {}, {}, "alice", date(2026, 10, 12))
    b = compose(flat, run(s.valuations("bob", flat.id)), [], {}, {}, "bob", date(2026, 10, 12))
    assert (a.my_share_percent, a.value) == (67.97, 135940.0) and (b.my_share_percent, b.value) == (32.03, 64060.0) and a.value_total == 200000.0
