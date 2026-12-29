# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.1: the Beni list is grouped in sections; the subtotals per currency add up to the grand total. Invented values only."""
import pytest
from test_assets_routes import P, env, make, op  # noqa: F401  (the fixture and helpers of the route tests)
from native_fixtures import CAROL

from finance_agent.assets import service
from finance_agent.view import contract as C


@pytest.mark.parametrize("cat,sub,want", [
    ("real_estate", "rental", "investment_property"), ("real_estate", "residence_primary", "property"), ("real_estate", None, "property"),
    ("real_estate", "land", "property"), ("vehicle", None, "vehicles"), ("watch", None, "valuables"), ("jewellery", None, "valuables"),
    ("art", None, "valuables"), ("collection", None, "valuables"), ("precious_metal", None, "valuables"),
    ("business", None, "stakes_other"), ("equity_stake", None, "stakes_other"), ("other", None, "stakes_other"), ("something_new", None, "stakes_other"),
])
def test_section_of(cat, sub, want):
    assert service.section_of(cat, sub) == want


def test_sections_add_up_to_the_grand_total_per_currency(env):  # noqa: F811
    c = env
    make(c, name="Flat A", value=200000, value_date="2026-10-01", subtype="residence_primary")
    make(c, name="Flat B", value=100000, value_date="2026-10-01", subtype="rental")
    make(c, name="Parking", value=15000, value_date="2026-10-01", subtype="other")
    op(c, "asset_create", {"name": "Small car", "category": "vehicle", "currency": "EUR", "value": 9000, "value_date": "2026-10-01"})
    op(c, "asset_create", {"name": "Dive watch", "category": "watch", "currency": "EUR", "value": 3000, "value_date": "2026-10-01"})
    op(c, "asset_create", {"name": "Old painting", "category": "art", "currency": "CHF", "value": 4000, "value_date": "2026-10-01"})
    op(c, "asset_create", {"name": "Coin box", "category": "collection", "currency": "EUR"})        # no value yet
    got = C.Assets.model_validate(c.get(P + "/assets", headers=CAROL).json())
    assert [g.key for g in got.groups] == ["property", "investment_property", "vehicles", "valuables"]
    by = {g.key: g for g in got.groups}
    assert [a for a in by["property"].asset_ids] and len(by["property"].asset_ids) == 2 and len(by["investment_property"].asset_ids) == 1
    assert by["valuables"].count_no_value == 1
    summed = {}
    for g in got.groups:
        for t in g.totals:
            s = summed.setdefault(t.currency, [0.0, 0])
            s[0] += t.value
            s[1] += t.count
    assert {k: (round(v[0], 2), v[1]) for k, v in summed.items()} == {t.currency: (t.value, t.count) for t in got.totals}
    # every listed asset is in exactly one section
    ids = [i for g in got.groups for i in g.asset_ids]
    assert sorted(ids) == sorted(a.id for a in got.assets)
