# SPDX-License-Identifier: MPL-2.0
"""SPEC 926.6: the golden vectors of the participations arithmetic (register, net equity floored at 0, cost basis, yields, multiple, money-weighted return)."""
import json
from datetime import date
from pathlib import Path

import pytest

from finance_agent.entities import calc

V = json.loads((Path(__file__).resolve().parents[2] / "contract" / "finance-read-v1" / "golden_vectors_entities.json").read_text(encoding="utf-8"))
d = date.fromisoformat


@pytest.mark.parametrize("v", V["register_ok"], ids=lambda v: v["name"])
def test_register_rules(v):
    assert calc.register_ok(v["percents"]) is v["ok"]
    if "unlisted" in v:
        assert calc.unlisted(v["percents"]) == v["unlisted"]


@pytest.mark.parametrize("v", V["net_equity"], ids=lambda v: v["name"])
def test_net_equity_is_floored_at_zero_and_never_invented(v):
    assert calc.net_equity_estimate(v["equity"], v["stake_percent"]) == v["expect"]


@pytest.mark.parametrize("v", V["cost_basis"], ids=lambda v: v["name"])
def test_cost_basis(v):
    assert calc.cost_basis(v["initial"], v["contributed"], v["returned"]) == v["expect"]


@pytest.mark.parametrize("v", V["money_weighted"], ids=lambda v: v["name"])
def test_money_weighted_return(v):
    got = calc.money_weighted([(d(day), amt) for day, amt in v["flows"]])
    assert got == (pytest.approx(v["expect"], abs=0.01) if v["expect"] is not None else None)


def test_money_weighted_return_zeroes_the_present_value():
    flows = [(d("2024-01-01"), -10000.0), (d("2025-06-01"), -2000.0), (d("2026-02-01"), 1000.0), (d("2026-12-31"), 14500.0)]
    r = calc.money_weighted(flows) / 100.0
    t0 = flows[0][0]
    assert abs(sum(a / (1 + r) ** ((x - t0).days / 365.0) for x, a in flows)) < 5.0      # the rate is the root, to the rounding of the percentage (two decimals)


@pytest.mark.parametrize("v", V["returns"], ids=lambda v: v["name"][:50])
def test_returns(v):
    fl = [calc.Flow(d(day), amt, kind) for day, amt, kind in v["flows"]]
    r = calc.returns(fl, d(v["period"][0]), d(v["period"][1]), v["initial_basis"], v["value_my_share"], d(v["acquired_on"]) if v["acquired_on"] else None, d(v["today"]))
    for k, want in v["expect"].items():
        assert getattr(r, k) == (pytest.approx(want, abs=0.005) if want is not None else None), k
    if not v["flows"] or v["value_my_share"] is None:
        assert r.warnings                                              # null with a warning, never zero


def test_a_loan_is_not_a_return_of_the_stake():
    base = [calc.Flow(d("2026-03-01"), 100.0, "dividend")]
    loan = base + [calc.Flow(d("2026-04-01"), 9000.0, "shareholder_loan_out"), calc.Flow(d("2026-05-01"), 300.0, "shareholder_loan_repayment"),
                   calc.Flow(d("2026-06-01"), 40.0, "shareholder_loan_interest")]
    a = calc.returns(base, d("2026-01-01"), d("2026-12-31"), 1000.0, 1200.0, d("2025-01-01"), d("2026-12-31"))
    b = calc.returns(loan, d("2026-01-01"), d("2026-12-31"), 1000.0, 1200.0, d("2025-01-01"), d("2026-12-31"))
    assert (a.total_gain, a.multiple, a.money_weighted_return, a.distributions_received) == (b.total_gain, b.multiple, b.money_weighted_return, b.distributions_received)


def test_directions_of_the_kinds():
    assert calc.sign_ok("dividend", 100) and not calc.sign_ok("dividend", -100)
    assert calc.sign_ok("capital_contribution", -100) and not calc.sign_ok("capital_contribution", 100)
    assert not calc.sign_ok("rent", 100)
