# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.11: the golden vectors of the assets arithmetic (equity, LTV, split loans, yields, cash-on-cash, versus expected)."""
import json
from datetime import date
from pathlib import Path

import pytest

from finance_agent.assets import calc

V = json.loads((Path(__file__).resolve().parents[2] / "contract" / "finance-read-v1" / "golden_vectors_assets.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("v", V["equity_ltv"], ids=lambda v: v["name"])
def test_equity_and_ltv(v):
    d = calc.debt([tuple(x) for x in v["debt"]])
    assert round(d, 2) == v["debt_total"]
    assert calc.equity(v["value_my_share"], d) == v["equity"]
    assert calc.ltv(v["value_my_share"], d) == v["ltv"]


@pytest.mark.parametrize("v", V["my_share"])
def test_my_share(v):
    assert calc.my_share(v["total"], v["share_percent"]) == v["mine"]


@pytest.mark.parametrize("v", V["split_ok"])
def test_split_loan_never_exceeds_one_hundred(v):
    assert calc.split_ok(v["allocations"]) is v["ok"]


@pytest.mark.parametrize("v", V["profitability"], ids=lambda v: v["name"][:40])
def test_profitability(v):
    es = [calc.Entry(date.fromisoformat(e["day"]), e["amount"], e["kind"]) for e in v["entries"]]
    ld = lambda k: date.fromisoformat(v[k]) if v.get(k) else None            # noqa: E731
    p = calc.profitability(es, date.fromisoformat(v["period"][0]), date.fromisoformat(v["period"][1]), v["value"], v["purchase_price"], v["down_payment"],
                           v["equity_now"], v["rent_expected_monthly"], ld("lease_start"), ld("lease_end"), v.get("equity_avg"))
    for k, want in v["expect"].items():
        assert getattr(p, k) == (pytest.approx(want, abs=0.005) if isinstance(want, float) else want), k
    if not v["entries"]:
        assert p.warnings and p.rent_received is None            # null with a warning, never zero


def test_mortgage_principal_is_a_transfer_not_a_cost():
    es = [calc.Entry(date(2026, 3, 1), 1000.0, "rent"), calc.Entry(date(2026, 3, 2), 700.0, "mortgage_principal")]
    p = calc.profitability(es, date(2026, 1, 1), date(2026, 12, 31), 100000.0, None, None, None)
    assert p.operating_costs == 0 and p.noi == 1000.0 and "mortgage_principal" in p.costs_by_kind


@pytest.mark.parametrize("v", V["average_equity"], ids=lambda v: v["name"])
def test_average_equity(v):
    from finance_agent.assets import service
    from finance_agent.assets.model import Valuation
    vals = [Valuation("a", date.fromisoformat(d), amt, "EUR", id=i) for i, (d, amt) in enumerate(v["valuations"], 1)]
    got = service.average_equity(vals, v["share_percent"], v["debt"], date.fromisoformat(v["period"][0]), date.fromisoformat(v["period"][1]))
    assert got == (pytest.approx(v["expect"], abs=0.01) if v["expect"] is not None else None)
