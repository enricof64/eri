# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.10 / 942.15.1: the portfolio engine against `golden_vectors_portfolio.json` (invented, hand-worked numbers)."""
from decimal import Decimal

import pytest

from finance_agent.native.portfolio import lots as L
from finance_agent.native.portfolio import perf_inputs as P
from finance_agent.native.portfolio import valuation as V
from finance_agent.native.portfolio.types import SnapshotDay, ValueStatus, dec
from finance_agent.view import engine

from test_portfolio_engine_support import (D, activity_from_vector, config, fx_from_vector, load_vectors,
                                           prices_from_vector)

VEC = load_vectors()
TOL = 1e-6


def ids(rows):
    return [r["name"] for r in rows]


@pytest.mark.parametrize("v", VEC["lots"], ids=ids(VEC["lots"]))
def test_lot_vectors(v):
    cfg = config(v["config"]["base_currency"], v["config"]["cost_method"], fx=fx_from_vector(v["fx"]) if v["fx"] else None)
    res = L.replay([activity_from_vector(a) for a in v["activities"]], cfg)
    exp = v["expected"]
    if "realised_base" in exp:
        assert res.realised().realised_base == dec(exp["realised_base"])
    if "realised_alt_base" in exp:
        assert res.realised().realised_alt_base == dec(exp["realised_alt_base"])
    for ccy, amount in exp.get("realised_local", {}).items():
        assert res.realised().realised_local[ccy] == dec(amount)
    if "open_lots" in exp:
        got = [(l.account_id, l.opened_on.isoformat(), l.quantity_open, l.cost_total, l.cost_total_base)
               for l in res.open_lots()]
        want = [(e["account"], e["opened_on"], dec(e["quantity"]), dec(e["cost_total"]),
                 dec(e["cost_total_base"]) if "cost_total_base" in e else got_base(got, e)) for e in exp["open_lots"]]
        assert got == want
    for acct, cash in exp.get("cash", {}).items():
        state = res.state_at(acct, res.last_day(acct))
        for ccy, amount in cash.items():
            assert state.cash.get(ccy, Decimal(0)) == dec(amount)
    if "issues" in exp:
        assert [i.code for i in res.issues] == exp["issues"]
    if "flow_events" in exp:
        assert len(res.flows) == exp["flow_events"]
    for pid, gain in exp.get("conversion_gain", {}).items():
        assert res.conversion_gains()[pid] == dec(gain)
    for k, amount in exp.get("income", {}).items():
        assert res.income_total()[k] == dec(amount)


def got_base(got, e):
    """Vectors state the base cost only where the currency differs from the base; elsewhere it equals the local cost."""
    return dec(e["cost_total"])


@pytest.mark.parametrize("v", VEC["valuation"], ids=ids(VEC["valuation"]))
def test_valuation_vectors(v):
    fx = fx_from_vector(v["fx"]) if v["fx"] else None
    cfg = config(v["config"]["base_currency"], v["config"]["cost_method"], fx=fx)
    res = L.replay([activity_from_vector(a) for a in v["activities"]], cfg)
    prices = prices_from_vector(v["prices"])
    for want in v["days"]:
        day = D(want["day"])
        series = V.daily_series(res, want["account"], prices, fx, end=day)
        snap = series[-1]
        assert snap.day == day
        assert snap.total_value == dec(want["total_value"])
        assert snap.status.value == want["status"]
        assert snap.excluded == want["excluded"]
        positions = {p.instrument: p for p in V.value_positions(res, want["account"], day, prices, fx)}
        for inst, (val, status) in want.get("positions", {}).items():
            assert positions[inst].value_status.value == status
            assert positions[inst].value_base == (None if val is None else dec(val))
        gains = {g.instrument: g for g in V.unrealised(list(positions.values()))}
        for inst, (local, base, ratio) in want.get("gain", {}).items():
            assert (gains[inst].gain, gains[inst].gain_base, gains[inst].gain_ratio) == (dec(local), dec(base), dec(ratio))


@pytest.mark.parametrize("q", VEC["fx"]["queries"], ids=lambda q: f'{q["base"]}{q["quote"]}@{q["day"]}')
def test_fx_gap_vectors(q):
    fx = fx_from_vector(VEC["fx"]["observations"])
    got = V.fx_rate(fx, q["base"], q["quote"], D(q["day"]))
    if q["rate"] is None:
        assert got is None
        return
    assert got.rate == dec(q["rate"])
    assert got.hops == q["hops"]
    if "status" in q:
        assert got.status == q["status"]


@pytest.mark.parametrize("v", VEC["performance"], ids=ids(VEC["performance"]))
def test_performance_vectors(v):
    rows = [SnapshotDay("A", D(r["day"]), {}, dec(r["total_value"]), dec(0), dec(r["total_value"]), dec(0), dec(r["flow"]),
                        ValueStatus(r["status"]), 0, tuple(r["flags"])) for r in v["rows"]]
    twr, chain = P.time_weighted(rows)
    if v["expected_twr"] is None:
        assert twr is None
    else:
        assert abs(twr - v["expected_twr"]) < TOL
    assert chain.quality == v["expected_quality"]
    assert chain.notes == v["expected_notes"]


@pytest.mark.parametrize("v", VEC["dietz"], ids=ids(VEC["dietz"]))
def test_dietz_vectors(v):
    got = engine.modified_dietz(float(v["start_value"]), float(v["end_value"]), [(D(d), float(a)) for d, a in v["flows"]],
                                D(v["start"]), D(v["end"]))
    assert abs(got - v["expected"]) < TOL


@pytest.mark.parametrize("v", VEC["xirr"], ids=ids(VEC["xirr"]))
def test_xirr_vectors(v):
    got = engine.mwr([(D(d), float(a)) for d, a in v["flows"]], float(v["end_value"]), D(v["end"]))
    assert abs(got - v["expected"]) < TOL


def test_allocation_vector():
    a = VEC["allocation"]
    from finance_agent.native.portfolio.types import PositionDay
    positions = [PositionDay("A", p["instrument"], D("2026-03-02"), dec(1), dec(0), None, p["currency"], dec(p["value_base"]),
                             dec(p["value_base"]), ValueStatus.FRESH) for p in a["positions"]]
    classes = {k: V.Classification(c["name"], c["kind"], c["asset_class"], regions={r: dec(w) for r, w in c["regions"].items()},
                                   sectors={r: dec(w) for r, w in c["sectors"].items()}) for k, c in a["classes"].items()}
    for dim, want in a["expected"].items():
        got = V.allocate(positions, classes, dim, {"EUR": dec(a["cash"]["EUR"])})
        assert {s["key"]: s["ratio"] for s in got.slices} == pytest.approx(want["slices"], abs=TOL)
        assert got.coverage_ratio == pytest.approx(want["coverage"], abs=TOL)


@pytest.mark.parametrize("v", VEC["scenarios"], ids=ids(VEC["scenarios"]))
def test_scenario_vectors(v):
    """End to end: activities and prices to the daily series, the flows and the chained return of the scope."""
    fx = fx_from_vector(v["fx"]) if v["fx"] else None
    res = L.replay([activity_from_vector(a) for a in v["activities"]], config(fx=fx))
    prices = prices_from_vector(v["prices"])
    end = D(v["through"])
    per_account = {a: V.daily_series(res, a, prices, fx, end=end) for a in v["accounts"]}
    scope = V.merge_snapshots(list(per_account.values()))
    exp = v["expected"]
    assert [r.flow for r in scope] == [dec(x) for x in exp["flows"]]
    assert [r.total_value for r in scope] == [dec(x) for x in exp["totals"]]
    twr, chain = P.time_weighted(scope)
    assert abs(twr - exp["twr"]) < TOL
    assert chain.notes == exp["notes"]
    for acct, value in exp.get("final_values", {}).items():
        assert per_account[acct][-1].total_value == dec(value)
