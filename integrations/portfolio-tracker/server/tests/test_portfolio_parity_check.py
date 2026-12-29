# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P5: the parity checker against Wealthfolio. A clean synthetic fixture gives zero differences; ONE injected defect per
kind of difference is detected; sign-off expiry, the probation model, exit codes and the not-comparable statements. Invented data only."""
import json
from datetime import date
from decimal import Decimal

import pytest
from portfolio_parity_support import (ASSET, BOUNDARY, CAROL, NATIVE, NATIVE2, REF, SENTINEL_TICKER, TODAY, FakeWealthfolio, add_instrument,
                                      check, clean_world, make_world, row)
from portfolio_store_support import make_backend, run

from finance_agent.native.portfolio import entry as E
from finance_agent.native.portfolio import parity as PAR
from finance_agent.native.portfolio import wf_import as WI
from finance_agent.native.portfolio.types import CostMethod
import re

D = Decimal


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


@pytest.fixture(autouse=True)
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")


@pytest.fixture(autouse=True)
def boundaries(tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_PORTFOLIO_BOUNDARIES_FILE", str(tmp_path / "boundaries.json"))


def kinds(rep):
    return {(d.layer, d.kind) for d in rep.differences}


def blocking(rep):
    return [d for d in rep.differences if d.blocking]


# ── two engines on identical fixtures ────────────────────────────────────────

def test_the_hand_worked_fixture_gives_zero_differences_and_says_what_it_could_not_compare(be):
    async def go():
        w = await clean_world(be)
        return await check(w), w.fake.calls
    rep, calls = run(go())
    assert rep.differences == [] and rep.passed and rep.open_blocking == 0
    assert {"ledger", "positions", "cost", "valuation", "prices", "realised", "income", "performance", "allocation"} <= set(rep.compared)
    why = {(n.layer, n.reason) for n in rep.notes}
    assert any(ly == "valuation" and "per-day" in r for ly, r in why)                    # no series from Wealthfolio: said, not faked
    assert set(calls) <= {"accounts", "activities", "holdings", "valuation", "valuation_series", "performance", "allocations", "quotes",
                          "realised_by_year"}                                              # reads only: the fake has no write method
    assert not hasattr(w_fake := FakeWealthfolio(), "put") and not hasattr(w_fake, "do_import")


def test_a_run_that_compared_nothing_is_not_a_pass(be):
    async def go():
        w = await make_world(be, FakeWealthfolio({REF: []}))
        await WI.commit(w.store, CAROL, await WI.build_plan(w.fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF]), 0, 0)
        return await check(w)
    rep = run(go())
    assert rep.differences == [] and sum(rep.compared.values()) == 0 and not rep.passed and rep.verdict == "fail"


# ── one injected defect per kind ─────────────────────────────────────────────

def act(w, wf_id):
    return next(r for r in w.fake.acts[REF] if r["id"] == wf_id)


DEFECTS = {
    "missing": (lambda w: w.fake.acts[REF].append(row("n-1", "2026-05-01", "DEPOSIT", amount=70)), ("ledger", "missing")),
    "extra": (lambda w: w.fake.acts[REF].remove(act(w, "a-7")), ("ledger", "extra")),
    "quantity": (lambda w: act(w, "a-2").update(quantity=11), ("ledger", "value")),
    "price": (lambda w: act(w, "a-3").update(unitPrice=111), ("ledger", "value")),
    "fx": (lambda w: act(w, "a-2").update(fxRate="0.9"), ("ledger", "value")),
    "date shift": (lambda w: act(w, "a-2").update(date="2026-01-12T00:00:00Z"), ("ledger", "date_shift")),
    "split handling": (lambda w: act(w, "a-4").update(splitRatio=3), ("ledger", "value")),
    "dividend": (lambda w: act(w, "a-5").update(amount=12), ("ledger", "value")),
}


@pytest.mark.parametrize("name", list(DEFECTS))
def test_each_kind_of_difference_is_detected_with_an_opaque_id_and_exit_1(be, name):
    mutate, expected = DEFECTS[name]

    async def go():
        w = await clean_world(be)
        mutate(w)
        return await check(w)
    rep = run(go())
    assert expected in kinds(rep) and not rep.passed and rep.open_blocking >= 1
    d = next(d for d in rep.differences if (d.layer, d.kind) == expected)
    assert len(d.id) >= 10 and d.account.startswith("acct-") and d.blocking
    if name == "split handling":
        assert any(x.field == "split_ratio" for x in rep.differences)
    if name == "dividend":
        assert any(x.layer == "income" and x.kind == "value" for x in rep.differences)
    if name in ("missing", "extra"):
        assert d.delta is None and d.magnitude is not None                                 # no absolute amount, only the order of magnitude


def test_the_results_layers_each_catch_their_own_defect(be):
    async def go():
        w = await clean_world(be)
        f = w.fake
        f.hold[REF][0] = PAR.WfHolding(f.hold[REF][0].ident, False, "EUR", D("37.5"), D("1400"), D("2343.75"))      # a split handled as 3:1
        f.hold[REF][1] = PAR.WfHolding(f.hold[REF][1].ident, True, "EUR", D("8700"), None, D("8700"))
        f.val[REF] = PAR.WfValuation(D("11000"), TODAY)
        f.quote[ASSET][date(2026, 6, 30)] = D("99")
        f.real[REF] = {2026: D("200")}
        f.perf[(REF, "ALL")] = PAR.WfPerf(D("0.5"), D("0.4"))
        f.alloc[REF] = {"region": {"Atlantis": D("1")}}
        return await check(w)
    rep = run(go())
    got = kinds(rep)
    assert {("positions", "value"), ("cost", "value"), ("valuation", "value"), ("prices", "price_difference"), ("realised", "value"),
            ("allocation", "source_difference")} <= got
    assert not rep.passed
    info = [d for d in rep.differences if d.kind == "source_difference"]
    assert info and not info[0].blocking                                                    # a source difference is shown, never failing alone
    perf = [d for d in rep.differences if d.layer == "performance"]
    assert perf == [] and any(n.layer == "performance" and "valuation layer differs" in n.reason for n in rep.notes)


def test_returns_are_compared_only_when_the_valuation_is_clean_and_each_has_its_tolerance(be):
    async def go():
        w = await clean_world(be)
        base = w.fake.perf[(REF, "ALL")]
        w.fake.perf[(REF, "ALL")] = PAR.WfPerf(base.twr + D("0.00005") if base.twr is not None else None, base.irr)
        near = await check(w)
        w.fake.perf[(REF, "ALL")] = PAR.WfPerf(base.twr + D("0.01") if base.twr is not None else D("0.01"), base.irr)
        far = await check(w)
        return base, near, far
    base, near, far = run(go())
    assert base.twr is not None and near.passed and any(d.layer == "performance" and d.field == "twr" for d in far.differences)


def test_the_return_is_compared_under_the_flow_at_start_of_day_convention_of_the_other_tool(be, monkeypatch):
    """The other tool chains `V_t / (V_{t-1} + F_t)`; the engine's published figure is end-of-day. The check compares the like-for-like
    figure: a stand-in for it far from the engine's own value is what the other tool must match, and the engine's value alone is not enough."""
    async def go():
        w = await clean_world(be)
        base = w.fake.perf[(REF, "ALL")]
        like = base.twr + D("0.0300")
        monkeypatch.setattr(PAR.perf_inputs, "time_weighted_flow_at_start", lambda series, start, end: float(like))
        engine = dict(w.fake.perf)
        for key, p in engine.items():
            w.fake.perf[key] = PAR.WfPerf(like, p.irr)
        matching = await check(w)
        w.fake.perf.update(engine)                                                     # the engine's own end-of-day figures
        engine_value = await check(w)
        return base, matching, engine_value
    base, matching, engine_value = run(go())
    assert base.twr is not None
    assert not [d for d in matching.differences if d.layer == "performance"]
    assert {d.field for d in engine_value.differences if d.layer == "performance"} == {"twr"}
    assert any("start-of-day" in c for c in PAR.CAVEATS["performance"])


def test_a_cash_difference_inside_the_tolerance_passes_and_outside_fails_and_a_tolerance_can_be_loosened(be):
    async def go():
        w = await clean_world(be)
        w.fake.hold[REF][1] = PAR.WfHolding(w.fake.hold[REF][1].ident, True, "EUR", D("8604.905"), None, D("8604.905"))
        ok = await check(w)
        w.fake.hold[REF][1] = PAR.WfHolding(w.fake.hold[REF][1].ident, True, "EUR", D("8604.95"), None, D("8604.95"))
        bad = await check(w)
        loose = await check(w, tol=PAR.Tolerances(cash=D("0.1")))
        return ok, bad, loose
    ok, bad, loose = run(go())
    assert ok.passed and any(d.field == "cash" for d in bad.differences) and loose.passed


def test_cost_is_not_compared_when_the_methods_differ_and_says_so(be):
    async def go():
        w = await clean_world(be, method=CostMethod.AVERAGE)
        return await check(w)
    rep = run(go())
    assert not any(d.layer == "cost" and d.kind == "value" for d in rep.differences)
    assert any(n.layer == "cost" and "methods differ" in n.reason for n in rep.notes)
    assert any(d.kind == "method_difference" and not d.blocking for d in rep.differences)


def test_wealthfolio_state_after_the_boundary_makes_the_current_layers_not_comparable(be):
    async def go():
        w = await clean_world(be)
        w.fake.acts[REF].append(row("p-1", "2026-08-01", "DEPOSIT", amount=5))       # in Wealthfolio only, after the boundary
        rep = await check(w)
        return rep, await check(w, to=date(2026, 12, 14))
    rep, earlier = run(go())
    assert rep.passed and any("different number of activities" in n.reason for n in rep.notes if n.layer == "positions")
    assert any("another day" in n.reason for n in earlier.notes if n.layer == "valuation")


def test_a_row_on_the_wrong_side_of_the_boundary_is_a_boundary_violation(be, on):
    async def go():
        w = await clean_world(be)
        await E.create_activity(be.store, CAROL, E.ActivityArgs(account_id=NATIVE, day=date(2026, 3, 3), type="DEPOSIT", amount="1", currency="EUR"))
        return await check(w)
    rep = run(go())
    assert ("ledger", "boundary_violation") in kinds(rep) and not rep.passed


def test_an_unmapped_instrument_in_the_holdings_is_missing_and_a_native_only_position_is_extra(be):
    async def go():
        w = await clean_world(be)
        w.fake.hold[REF].append(PAR.WfHolding(WI.Identity(asset_id="wf-asset-unknown", ticker="NOPE"), False, "EUR", D(3), D(30), D(33)))
        w.fake.hold[REF][0] = PAR.WfHolding(WI.Identity(asset_id="wf-asset-other", ticker="OTHR"), False, "EUR", D(25), D("1351.25"), D("1562.5"))
        return await check(w)
    rep = run(go())
    assert {k for k in kinds(rep) if k[0] == "positions"} >= {("positions", "missing"), ("positions", "extra")}


def test_the_allocation_layer_compares_asset_and_currency_ratios(be):
    async def go():
        w = await clean_world(be)
        clean = await check(w)
        w.fake.hold[REF][1] = PAR.WfHolding(w.fake.hold[REF][1].ident, True, "EUR", D("8604.90"), None, D("1000"))
        return clean, await check(w)
    clean, off = run(go())
    assert clean.compared["allocation"] >= 2 and any(d.layer == "allocation" and d.kind == "value" for d in off.differences)


def test_prices_are_compared_on_month_ends_and_a_missing_mapping_is_said(be):
    async def go():
        w = await clean_world(be)
        ok = await check(w)
        w.fake.quote[ASSET] = None
        none = await check(w)
        return ok, none
    ok, none = run(go())
    assert ok.compared["prices"] >= 6 and ok.covered["month_end"] is False          # prices never count towards the month-end coverage
    assert any(n.layer == "prices" and "could not be read" in n.reason for n in none.notes)


# ── sign-off ─────────────────────────────────────────────────────────────────

def test_a_signoff_accepts_a_known_difference_and_expires_when_the_numbers_change(be):
    async def go():
        w = await clean_world(be)
        act(w, "a-3").update(unitPrice=111)
        first = await check(w)
        sign = {d.id: "different adjusted close" for d in first.differences}
        again = await check(w, signoff=sign)
        act(w, "a-3").update(unitPrice=112)
        changed = await check(w, signoff=sign)
        return first, again, changed
    first, again, changed = run(go())
    assert not first.passed and again.passed and all(d.signed_off for d in again.differences) and again.stale_signoffs == 0
    assert not changed.passed and changed.stale_signoffs >= 1 and not any(d.signed_off for d in changed.differences)


def test_ids_are_stable_across_runs_and_identical_rows_keep_distinct_ids(be):
    async def go():
        w = await clean_world(be)
        w.fake.acts[REF] += [row("m-1", "2026-05-01", "DEPOSIT", amount=70), row("m-2", "2026-05-01", "DEPOSIT", amount=70)]
        return await check(w), await check(w)
    a, b = run(go())
    ida = [d.id for d in a.differences]
    assert ida == [d.id for d in b.differences] and len(set(ida)) == len(ida) and any("." in i for i in ida)


# ── refusals ─────────────────────────────────────────────────────────────────

def test_a_boundary_that_is_not_the_recorded_one_is_a_refusal_not_a_difference(be):
    async def go():
        w = await clean_world(be)
        return await PAR.compare(w.fake, w.store, w.aliases, CAROL, WI.Boundary(date(2026, 8, 1)), [REF], to=TODAY, today=TODAY)
    with pytest.raises(PAR.ParityRefusal):
        run(go())


def test_no_import_no_recorded_boundary_is_a_refusal(be):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        return await check(w)
    with pytest.raises(PAR.ParityRefusal):
        run(go())


def test_the_cli_exit_codes_0_1_2_and_the_signoff_and_report_files(be, tmp_path):
    env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", "FINANCE_PORTFOLIO_BOUNDARIES_FILE": str(tmp_path / "boundaries.json"),
           "FINANCE_PORTFOLIO_PARITY_STATE_FILE": str(tmp_path / "state.json")}
    out = []

    async def cli(w, *extra, env=env):
        return await PAR.run(["--person", CAROL, "--boundary", "2026-07-01", "--account", REF, *extra], source=w.fake, store=w.store,
                             aliases=w.aliases, env=env, out=out.append, today=TODAY)

    async def go():
        w = await clean_world(be, **{})
        ok = await cli(w, "--json", "--report-file", str(tmp_path / "r.json"))
        act(w, "a-3").update(unitPrice=111)
        bad = await cli(w)
        ids = json.loads(await _json(w, cli, out))["differences"]
        (tmp_path / "sign.json").write_text(json.dumps({d["id"]: "known" for d in ids}))
        signed = await cli(w, "--signoff", str(tmp_path / "sign.json"))
        off = await cli(w, env={})
        wrong = await cli(w, "--tol", "nonsense=1")
        future = await PAR.run(["--person", CAROL, "--boundary", "2026-07-01", "--account", REF, "--to", "2027-01-01"], source=w.fake,
                               store=w.store, aliases=w.aliases, env=env, out=out.append, today=TODAY)
        return ok, bad, signed, off, wrong, future
    assert run(go()) == (0, 1, 0, 2, 2, 2)
    assert oct((tmp_path / "r.json").stat().st_mode & 0o777) == "0o600"


async def _json(w, cli, out):
    out.clear()
    await cli(w, "--json")
    return out[-1]


# ── probation ────────────────────────────────────────────────────────────────

def _days(n, start=date(2026, 11, 1)):
    from datetime import timedelta
    return [start + timedelta(days=i) for i in range(n)]


def passing(state, day, **cov):
    c = {"month_end": False, "dividend": False, "split": None, **cov}
    return PAR.advance(state, day, True, c, 0)


def test_thirty_clean_consecutive_days_with_coverage_make_it_ready_and_eligible_when_fresh():
    s, days = None, _days(30)
    for i, d in enumerate(days):
        s = passing(s, d, month_end=(i == 29), dividend=(i == 3), split=True if i == 1 else None)
    st = PAR.probation_status(s, days[-1])
    assert (st["status"], st["streak"], st["eligible"], st["fresh"]) == ("ready", 30, True, True)
    old = PAR.probation_status(s, days[-1] + __import__("datetime").timedelta(days=8))
    assert old["status"] == "ready" and old["fresh"] is False and old["eligible"] is False


def test_a_failure_a_gap_day_or_missing_coverage_stops_it_and_a_day_counts_once():
    days = _days(30)
    s = None
    for d in days:
        s = passing(s, d, month_end=True, dividend=True)
    assert PAR.probation_status(s, days[-1])["status"] == "ready"
    again = PAR.advance(s, days[-1], True, {"month_end": True, "dividend": True}, 0)          # the same day twice
    assert PAR.probation_status(again, days[-1])["streak"] == 30
    failed = PAR.advance(s, days[-1], False, {}, 2)                                         # today's rerun fails: replaces today
    st = PAR.probation_status(failed, days[-1])
    assert st["status"] == "failing" and st["streak"] == 0 and st["eligible"] is False
    gap = PAR.advance(s, days[-1] + __import__("datetime").timedelta(days=2), True, {"month_end": True, "dividend": True}, 0)
    assert PAR.probation_status(gap, days[-1] + __import__("datetime").timedelta(days=2))["streak"] == 1
    nocov = None
    for d in days:
        nocov = passing(nocov, d)
    assert PAR.probation_status(nocov, days[-1])["status"] == "in_probation"
    nosplit = None
    for d in days:
        nosplit = passing(nosplit, d, month_end=True, dividend=True, split=False)
    assert PAR.probation_status(nosplit, days[-1])["status"] == "in_probation"          # the history has a split that was never covered


def test_without_a_file_nobody_is_eligible_and_a_record_is_written_only_on_request(be, tmp_path):
    state = tmp_path / "state.json"
    env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", "FINANCE_PORTFOLIO_BOUNDARIES_FILE": str(tmp_path / "boundaries.json"),
           "FINANCE_PORTFOLIO_PARITY_STATE_FILE": str(state)}
    out = []

    async def go():
        w = await clean_world(be)
        base = ["--person", CAROL, "--boundary", "2026-07-01", "--account", REF]
        await PAR.run(base, source=w.fake, store=w.store, aliases=w.aliases, env=env, out=out.append, today=TODAY)
        none = state.exists()
        await PAR.run([*base, "--record"], source=w.fake, store=w.store, aliases=w.aliases, env=env, out=out.append, today=TODAY)
        return none

    assert run(go()) is False and state.exists() and oct(state.stat().st_mode & 0o777) == "0o600"
    st = PAR.probation_status(PAR.read_state(env)["people"][CAROL], TODAY)
    assert st["status"] == "in_probation" and st["streak"] == 1 and st["last_pass"] == TODAY.isoformat() and st["fresh"] is True
    assert PAR.probation_status(PAR.read_state({})["people"] if PAR.read_state({}) else None, TODAY)["status"] == "none"
    text = state.read_text()
    assert CAROL in text and NATIVE not in text and REF not in text


def test_the_state_file_name_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_PORTFOLIO_PARITY_STATE_FILE", str(tmp_path / "s.json"))
    assert PAR.read_state() == {}
    PAR._write_state(str(tmp_path / "s.json"), {"people": {}})
    assert PAR.read_state() == {"people": {}}


def test_the_state_file_defaults_next_to_the_boundaries_file_and_fails_closed(tmp_path):
    env = {"FINANCE_PORTFOLIO_BOUNDARIES_FILE": str(tmp_path / "boundaries.json")}
    assert PAR._state_path(env) == str(tmp_path / "portfolio-parity-state.json")
    assert PAR._state_path({**env, "FINANCE_PORTFOLIO_PARITY_STATE_FILE": str(tmp_path / "x.json")}) == str(tmp_path / "x.json")
    assert PAR._state_path({}) == "" and PAR.read_state({}) == {}                  # neither variable: nothing is guessed
    PAR._write_state(PAR._state_path(env), {"people": {}})
    assert PAR.read_state(env) == {"people": {}}


# ── the REST source: shapes it parses, and what it will not do ───────────────

def test_the_rest_parsers_read_the_shapes_the_wrapper_already_reads():
    rows = [{"holdingType": "security", "instrument": {"id": "x", "symbol": "ZZ", "currency": "usd", "isin": "xx"}, "quantity": 2,
             "marketValue": {"local": 10, "base": 9}, "costBasis": {"base": 8}},
            {"holdingType": "cash", "localCurrency": "eur", "marketValue": {"local": 5, "base": 5}}]
    h = PAR.parse_holdings(rows)
    assert (h[0].quantity, h[0].value_base, h[0].cost_base, h[0].currency) == (D(2), D(9), D(8), "USD")
    assert h[1].cash and h[1].quantity == D(5) and h[1].currency == "EUR"
    assert PAR.parse_performance({"returns": {"twr": 0.1, "irr": "0.2"}}) == PAR.WfPerf(D("0.1"), D("0.2"))
    assert PAR.parse_performance({}) is None
    a = PAR.parse_allocations({"regions": {"categories": [{"categoryName": "Atlantis", "percentage": 60}]}})
    assert a == {"region": {"Atlantis": D("0.6")}}
    assert PAR.parse_quotes([{"timestamp": "2026-01-02T00:00:00Z", "close": 3}, {"date": "bad", "close": 1}]) == {date(2026, 1, 2): D(3)}


def test_the_rest_parity_source_gives_none_for_what_wealthfolio_does_not_offer_per_account():
    from portfolio_parity_support import RawFakeClient

    class Client(RawFakeClient):
        async def quote_history(self, asset_id):
            return [{"timestamp": "2026-03-31T00:00:00Z", "close": 5}]

        async def holdings(self, account):
            return []

    src = PAR.RestParitySource(Client(FakeWealthfolio()))
    assert run(src.valuation_series(REF, [TODAY])) is None and run(src.realised_by_year(REF)) is None
    assert run(src.performance(None, "ALL", TODAY, TODAY)) is None
    got = run(src.quotes(WI.Identity(asset_id="a"), date(2026, 1, 1), TODAY))
    assert got == {date(2026, 3, 31): D(5)}
    with pytest.raises(AttributeError):
        run(src._quotes.put_manual_quote("x"))
    with pytest.raises(AttributeError):
        src._wf.do_import


def test_sample_days_are_month_ends_plus_the_last_day():
    assert PAR.sample_days(date(2026, 1, 10), date(2026, 3, 15)) == [date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 15)]
    assert PAR.sample_days(None, TODAY) == []


def test_rows_wealthfolio_has_that_cannot_be_represented_are_differences_never_silent(be):
    async def go():
        w = await clean_world(be)
        w.fake.acts[REF] += [row("u-1", "2026-02-03", "ADJUSTMENT", amount=5), row("u-2", "2026-02-04", "BUY", quantity=0, unitPrice=5, asset=True),
                             row("a-7", "2026-06-10", "WITHDRAWAL", amount=200)]
        return await check(w)
    rep = run(go())
    fields = {d.field for d in rep.differences if d.kind == "missing"}
    assert {"type:ADJUSTMENT", "skipped:quantity", "duplicate_id"} <= fields and not rep.passed


def test_month_end_coverage_comes_only_from_a_clean_valuation_on_a_month_end(be):
    async def go():
        w = await clean_world(be)
        nov30 = date(2026, 11, 30)
        f = w.fake
        f.hold[REF][0] = PAR.WfHolding(f.hold[REF][0].ident, False, "EUR", D(25), D("1351.25"), D("1525"))      # 25 x 61, the close of that day
        f.hold[REF][1] = PAR.WfHolding(f.hold[REF][1].ident, True, "EUR", D("8604.90"), None, D("8604.90"))
        f.val[REF] = PAR.WfValuation(D("10129.90"), nov30)
        month_end = await check(w, to=nov30, today=nov30)
        f.val[REF] = PAR.WfValuation(D("9000"), nov30)
        broken = await check(w, to=nov30, today=nov30)
        return month_end, broken
    month_end, broken = run(go())
    assert month_end.covered["month_end"] is True and broken.covered["month_end"] is False


def test_dividend_coverage_needs_a_dividend_in_the_history_and_a_clean_positions_and_valuation_comparison(be):
    async def go():
        w = await clean_world(be)
        clean = await check(w)
        w.fake.val[REF] = PAR.WfValuation(D("9000"), TODAY)
        broken = await check(w)
        return clean, broken
    clean, broken = run(go())
    assert clean.covered["dividend"] is True and broken.covered["dividend"] is False and clean.covered["split"] is True


def test_every_report_says_what_a_pass_does_not_cover(be):
    async def go():
        return await check(await clean_world(be))
    rep = run(go())
    d = rep.as_dict()["layers"]
    assert "past dates" in d["positions"]["caveats"][0] and "lots" in d["cost"]["caveats"][0] and "wrapper screens" in d["income"]["caveats"][0]
    assert "not compared" in PAR.render_text(rep) or "note:" in PAR.render_text(rep)


def test_realised_gain_tolerance_is_per_disposal_and_money_weighted_rate_prefers_the_annualised_figure(be):
    async def go():
        w = await clean_world(be)
        w.fake.real[REF] = {2026: D("147.76")}
        ok = await check(w)
        w.fake.real[REF] = {2026: D("147.80")}
        bad = await check(w)
        return ok, bad
    ok, bad = run(go())
    assert ok.passed and any(d.layer == "realised" for d in bad.differences)
    perf = PAR.parse_performance({"returns": {"twr": 0.1, "irr": 0.9, "annualizedIrr": 0.2}})
    assert perf == PAR.WfPerf(D("0.1"), D("0.2"))
    assert PAR.parse_performance({"returns": {"irr": 0.3}}).irr == D("0.3")


def test_record_needs_a_run_for_today(be, tmp_path):
    env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", "FINANCE_PORTFOLIO_BOUNDARIES_FILE": str(tmp_path / "boundaries.json"),
           "FINANCE_PORTFOLIO_PARITY_STATE_FILE": str(tmp_path / "state.json")}
    out = []

    async def go():
        w = await clean_world(be)
        return await PAR.run(["--person", CAROL, "--boundary", "2026-07-01", "--account", REF, "--to", "2026-12-14", "--record"], source=w.fake,
                             store=w.store, aliases=w.aliases, env=env, out=out.append, today=TODAY)
    assert run(go()) == 2 and not (tmp_path / "state.json").exists() and "today" in out[-1]


# ── read-only against the native store, and transfers imported in two runs ───

WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP|TRUNCATE|GRANT)", re.I)


def test_the_checker_and_the_preview_only_select_from_the_native_store(be):
    if be.pg is None:
        pytest.skip("statements are only recorded by the Postgres fake")

    async def go():
        w = await clean_world(be)
        be.pg.executed.clear()
        await check(w)
        await WI.build_plan(w.fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF])
        return list(be.pg.executed)
    statements = run(go())
    assert statements and not [s for s, _ in statements if WRITE.match(s)]


def test_a_transfer_leg_imported_in_an_earlier_run_is_never_paired_with_a_new_one(be):
    async def go():
        fake = FakeWealthfolio({REF: [row("t-1", "2026-03-01", "TRANSFER_OUT", amount=100)],
                                "wf-acct-bbb": [dict(row("t-2", "2026-03-01", "TRANSFER_IN", amount=100), accountId="wf-acct-bbb")]},
                               accounts=[{"id": REF, "currency": "EUR"}, {"id": "wf-acct-bbb", "currency": "EUR"}])
        w = await make_world(be, fake, two=True)
        first = await WI.build_plan(fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF])
        await WI.commit(w.store, CAROL, first, first.new, first.doubtful)
        second = await WI.build_plan(fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF, "wf-acct-bbb"])
        await WI.commit(w.store, CAROL, second, second.new, second.doubtful)
        rows = await w.store.activities(CAROL)
        third = await WI.build_plan(fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF, "wf-acct-bbb"])
        return second, rows, third, await PAR.compare(fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF, "wf-acct-bbb"], to=TODAY, today=TODAY)
    second, rows, third, rep = run(go())
    assert all(r.flow.value == "external" and r.pair_id is None for r in rows) and sum(a.unpaired_transfers for a in second.accounts) == 2
    assert third.accounts[1].present == 1 and not any(d.field in ("pair", "flow") for d in rep.differences)


def test_an_internal_leg_without_its_counterpart_is_a_ledger_difference(be):
    async def go():
        fake = FakeWealthfolio({REF: [row("t-1", "2026-03-01", "TRANSFER_OUT", amount=100)],
                                "wf-acct-bbb": [dict(row("t-2", "2026-03-01", "TRANSFER_IN", amount=100), accountId="wf-acct-bbb")]},
                               accounts=[{"id": REF, "currency": "EUR"}, {"id": "wf-acct-bbb", "currency": "EUR"}])
        w = await make_world(be, fake, two=True)
        plan = await WI.build_plan(fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF, "wf-acct-bbb"])
        await WI.commit(w.store, CAROL, plan, plan.new, plan.doubtful)
        assert {r.flow.value for a in plan.accounts for r in a.new_rows} == {"internal"}
        fake.acts.pop("wf-acct-bbb")                                  # one leg disappears in Wealthfolio ...
        # ... and its stored row is voided natively: the other leg is now an internal transfer with no partner
        mate = next(r for r in await w.store.activities(CAROL, [NATIVE2]))
        await w.store.void(CAROL, mate.id)
        return await PAR.compare(fake, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF], to=TODAY, today=TODAY)
    rep = run(go())
    assert any(d.layer == "ledger" and d.field == "pair" for d in rep.differences)
