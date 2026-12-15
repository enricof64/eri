# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P4: movers and classification precedence against hand-worked vectors (invented numbers)."""
import json
import os
from datetime import date
from decimal import Decimal

import pytest
from test_portfolio_engine_support import D, activity_from_vector, config, prices_from_vector

from finance_agent.native.portfolio import classify, lots, movers

VECTORS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "contract", "finance-read-v1",
                       "golden_vectors_portfolio_view.json")
with open(VECTORS, encoding="utf-8") as fh:
    V = json.load(fh)["vectors"]


@pytest.mark.parametrize("case", V["movers"], ids=lambda c: c["name"][:50])
def test_movers_vectors(case):
    acts = [activity_from_vector(a) for a in case["activities"]]
    prices = prices_from_vector(case["prices"])
    result = lots.replay(acts, config(prices=prices))
    res = movers.compute(result, acts, prices, None, ["A"], D(case["start"]), D(case["end"]))
    got = {r.instrument: r for r in res.rows}
    assert set(got) == {e["instrument"] for e in case["expected"]}
    for e in case["expected"]:
        r = got[e["instrument"]]
        assert float(r.value_start) == pytest.approx(e["value_start"], abs=1e-6)
        assert float(r.value_end) == pytest.approx(e["value_end"], abs=1e-6)
        assert float(r.net_flow) == pytest.approx(e["net_flow"], abs=1e-6)
        assert r.change_abs == pytest.approx(e["change_abs"], abs=1e-6)
        if e["change_ratio"] is None:
            assert r.change_ratio is None
        else:
            assert r.change_ratio == pytest.approx(e["change_ratio"], abs=1e-6)
    assert [list(s) for s in res.skipped] == case["skipped"]


def test_the_first_day_of_the_scope_counts_its_purchase_as_a_flow():
    acts = [activity_from_vector(dict(id="b", account="A", day="2026-03-01", type="BUY", instrument="X", quantity="10",
                                      unit_price="100", amount="1000", currency="EUR"))]
    prices = prices_from_vector([dict(listing="X", day="2026-04-30", close="110", currency="EUR")])
    res = movers.compute(lots.replay(acts, config()), acts, prices, None, ["A"], D("2026-03-01"), D("2026-04-30"))
    assert res.rows[0].change_abs == pytest.approx(100) and res.rows[0].value_start == 0


def test_an_oversold_sale_the_engine_refused_is_not_a_flow():
    acts = [activity_from_vector(dict(id="b", account="A", day="2026-03-01", type="BUY", instrument="X", quantity="1",
                                      unit_price="100", amount="100", currency="EUR")),
            activity_from_vector(dict(id="s", account="A", day="2026-04-10", type="SELL", instrument="X", quantity="5",
                                      unit_price="100", amount="500", currency="EUR"))]
    prices = prices_from_vector([dict(listing="X", day="2026-03-31", close="100", currency="EUR"),
                                 dict(listing="X", day="2026-04-30", close="110", currency="EUR")])
    res = movers.compute(lots.replay(acts, config()), acts, prices, None, ["A"], D("2026-03-31"), D("2026-04-30"))
    assert res.rows[0].net_flow == 0 and res.rows[0].change_abs == pytest.approx(10)


def test_best_and_worst_are_ranked_by_the_absolute_change_and_capped():
    mk = lambda i, ch: movers.MoverRow(i, Decimal(100), Decimal(100), Decimal(0), ch, None)       # noqa: E731
    rows = [mk(f"S{i}", float(v)) for i, v in enumerate([5, -3, 9, 0, 1, 2, 7, -8, 4, 6, 3])]
    best, worst = movers.best_worst(rows)
    assert [r.change_abs for r in best] == [9, 7, 6, 5, 4] and [r.change_abs for r in worst] == [-8, -3]


@pytest.mark.parametrize("case", V["classification"], ids=lambda c: c["name"][:50])
def test_classification_vectors(case):
    recs = [classify.ClassRecord(r["instrument"], r["source"], D(r["as_of"]) if r.get("as_of") else None,
                                 kind=r.get("kind", ""), asset_class=r.get("asset_class", ""), currency=r.get("currency", ""),
                                 regions={k: Decimal(v) for k, v in r.get("regions", {}).items()},
                                 sectors={k: Decimal(v) for k, v in r.get("sectors", {}).items()}) for r in case["records"]]
    res = classify.resolve(recs, D(case["today"]))
    assert set(res.classes) == set(case["expected"])
    for inst, e in case["expected"].items():
        c = res.classes[inst]
        assert (c.kind, c.asset_class, c.currency) == (e["kind"], e["asset_class"], e["currency"])
        assert {k: float(v) for k, v in c.regions.items()} == e["regions"]
        assert {k: float(v) for k, v in c.sectors.items()} == e["sectors"]
    assert res.stale == case["stale"]


def test_non_positive_weights_are_dropped_and_unknown_sources_rank_last():
    recs = [classify.ClassRecord("F", "other-source", None, regions={"Asia": Decimal(1)}),
            classify.ClassRecord("F", "yahoo", date(2026, 10, 11), regions={"US": Decimal(1), "Bad": Decimal(0)})]
    res = classify.resolve(recs, date(2026, 10, 12))
    assert dict(res.classes["F"].regions) == {"US": Decimal(1)}


def test_the_flag_needs_both_switches_and_is_read_at_call_time():
    from finance_agent.native.portfolio.source import enabled
    assert not enabled({}) and not enabled({"FINANCE_PORTFOLIO_ENABLED": "1"}) and not enabled({"FINANCE_NATIVE_ENABLED": "1"})
    assert enabled({"FINANCE_PORTFOLIO_ENABLED": "true", "FINANCE_NATIVE_ENABLED": "on"})
    assert not enabled({"FINANCE_PORTFOLIO_ENABLED": "0", "FINANCE_NATIVE_ENABLED": "1"})
