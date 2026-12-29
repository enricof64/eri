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


def test_each_co_owner_sees_their_share_of_the_linked_loan():
    from datetime import date
    from finance_agent.assets import service
    from finance_agent.assets.model import AssetRec, Link, Owner, Valuation
    rec = AssetRec(id="h1", scope="joint:home", person="alice", name="House", category="real_estate", currency="EUR", owners=[Owner("alice", 50.0), Owner("bob", 50.0)])
    vals = [Valuation(asset_id="h1", on_date=date(2026, 6, 1), amount=400000.0, currency="EUR", source="manual", kind="declared", accepted=True)]
    links = [Link(kind="liability", target_id="l1", asset_id="h1", allocation_percent=None)]
    loans = {"l1": service.LoanInfo("l1", "Mortgage", "EUR", 200000.0, date(2026, 6, 1), "manual")}
    seen = {p: service.compose(rec, vals, links, {}, loans, p, date(2026, 10, 1)) for p in ("alice", "bob")}
    for c in seen.values():
        assert (c.value, c.debt, c.equity, c.ltv) == (200000.0, 100000.0, 100000.0, 50.0)
    assert sum(c.debt for c in seen.values()) == 200000.0         # the household still owes the loan once
    sole = AssetRec(id="h2", scope="person:alice", person="alice", name="Flat", category="real_estate", currency="EUR", owners=[Owner("alice", 100.0)])
    c = service.compose(sole, [Valuation(asset_id="h2", on_date=date(2026, 6, 1), amount=100000.0, currency="EUR", source="manual", kind="declared", accepted=True)],
                        [Link(kind="liability", target_id="l1", asset_id="h2", allocation_percent=50.0)], {}, loans, "alice", date(2026, 10, 1))
    assert c.debt == 100000.0


@pytest.mark.parametrize("value,price,share,want", [
    (300000, 200000, 50, (50000.0, 50.0)), (150000, 200000, 100, (-50000.0, -25.0)), (100000, 100000, None, (0.0, 0.0)),
    (None, 200000, 50, (None, None)), (300000, None, 50, (None, None)), (300000, 0, 50, (None, None)),
])
def test_gain_since_purchase_is_the_whole_gain_times_my_share(value, price, share, want):
    assert calc.gain(value, price, share) == want


def test_the_rental_block_takes_the_registration_fields_and_refuses_the_rest():
    from finance_agent.assets import model as M
    r = M.clean_rental({"mode": "mixed", "rent_day": "5", "income_keywords": ["Booking Payout", "booking payout", "air host"], "activity_id": 3, "rent_expected_monthly": 700})
    assert r == {"rent_expected_monthly": 700.0, "mode": "mixed", "rent_day": 5, "income_keywords": ["booking payout", "air host"], "activity_id": 3}
    for bad in ({"mode": "weekly"}, {"rent_day": 0}, {"rent_day": 32}, {"income_keywords": ["ab"]}, {"income_keywords": ["x" * 41]}, {"income_keywords": "booking"},
                {"activity_id": 0}, {"unknown": 1}):
        with pytest.raises(ValueError):
            M.clean_rental(bad)


def test_market_indicator_needs_both_numbers_and_is_never_a_value():
    from finance_agent.assets import service
    from finance_agent.assets.model import AssetRec
    mk = lambda cat="real_estate", **at: AssetRec(id="a", scope="person:x", person="x", name="n", category=cat, currency="EUR", attributes=at)  # noqa: E731
    got = service.market_indicator(mk(area_m2=60, ref_price_m2=3000, ref_price_source="open sales data, my commune", ref_price_date="2026-10-12"), 150000.0)
    assert (got.amount, got.per_m2, got.area_m2, got.versus_declared_percent, got.as_of) == (180000.0, 3000.0, 60.0, 20.0, "2026-10-12")
    assert service.market_indicator(mk(area_m2=60), 150000.0) is None and service.market_indicator(mk(ref_price_m2=3000), 1.0) is None
    assert service.market_indicator(mk(area_m2="abc", ref_price_m2=3000), 1.0) is None and service.market_indicator(mk(area_m2=-5, ref_price_m2=3000), 1.0) is None
    assert service.market_indicator(mk("watch", area_m2=60, ref_price_m2=3000), 1.0) is None
    assert service.market_indicator(mk(area_m2=60, ref_price_m2=3000), None).versus_declared_percent is None
