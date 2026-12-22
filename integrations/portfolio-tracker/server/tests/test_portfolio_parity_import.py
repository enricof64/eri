# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P5: the import of the owner's Wealthfolio history into the native portfolio (read-only source, hard boundary,
preview then commit, idempotent, instrument review list). Invented people, tickers, accounts and amounts only; both store backends."""
import json
from datetime import date
from decimal import Decimal

import pytest
from portfolio_parity_support import (AFTER, ASSET, BOUNDARY, CAROL, ISIN_A, NATIVE, NATIVE2, REF, REF2, SENTINEL_AMOUNT, SENTINEL_NAME,
                                      SENTINEL_TICKER, TODAY, FakeWealthfolio, RawFakeClient, add_instrument, add_prices, make_world,
                                      prices, row, run_import)
from portfolio_store_support import make_backend, run

from finance_agent.native import boundary as B
from finance_agent.native import history as H
from finance_agent.native.portfolio import entry as E
from finance_agent.native.portfolio import wf_import as WI
from finance_agent.native.portfolio.lots import EngineConfig, replay
from finance_agent.native.portfolio.types import CostMethod

D = Decimal


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")


@pytest.fixture
def env(tmp_path):
    return {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", WI.ENV_BOUNDARIES: str(tmp_path / "boundaries.json")}


def plan_of(w, env=None, refs=(REF,), boundary=BOUNDARY, create=False):
    return WI.build_plan(w.fake, w.store, w.aliases, CAROL, WI.Boundary(boundary), list(refs), create_instruments=create, env=env)


# ── preview writes nothing; the plan counts what it sees ─────────────────────

def test_preview_writes_nothing_and_counts_every_kind_of_row(be, env):
    async def go():
        fake = FakeWealthfolio({REF: [*[dict(r) for r in __import__("portfolio_parity_support").history_rows()], *AFTER,
                                      row("d-1", "2026-02-02", "DEPOSIT", amount=5, isDraft=True),
                                      row("u-1", "2026-02-03", "ADJUSTMENT", amount=5)]})
        w = await make_world(be, fake)
        await add_instrument(w)
        plan = await plan_of(w, env)
        return plan, await be.store.activities(CAROL), fake.calls
    plan, stored, calls = run(go())
    a = plan.accounts[0]
    assert stored == [] and set(calls) <= {"accounts", "activities"}
    assert (a.new, a.present, a.feed_skipped, a.from_boundary, a.drafts, a.waiting, a.doubtful) == (7, 0, 1, 1, 1, 0, 0)
    assert a.unsupported_types == {"ADJUSTMENT": 1} and a.splits == 1 and plan.refusals == []


def test_commit_gives_the_hand_worked_portfolio_and_a_second_run_adds_nothing(be, env):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        plan, res = await run_import(w, env=env)
        rows = await be.store.activities(CAROL, [NATIVE])
        again, res2 = await run_import(w, env=env)
        return plan, res, rows, again, res2, await be.store.activities(CAROL, [NATIVE])
    plan, res, rows, again, res2, after = run(go())
    assert res["added"] == 7 and res["boundaries_recorded"] == 1 and again.new == 0 and res2["added"] == 0 and len(after) == 7
    assert all(a.source.startswith("wealthfolio:") and a.fingerprint and len(a.fingerprint) == 64 for a in rows)
    res_ = replay(rows, EngineConfig("EUR", CostMethod.FIFO))
    st = res_.state_at(NATIVE, date(2026, 12, 31))
    pos = next(iter(st.positions.values()))
    assert (pos.quantity, pos.cost_total, st.cash["EUR"]) == (D(25), D("1351.25"), D("8604.90"))
    assert res_.realised(NATIVE).realised_base == D("147.75")
    assert [a.type.value for a in rows if a.type.value == "SPLIT"] and [a.split_ratio for a in rows if a.split_ratio] == [D(2)]


def test_the_fingerprint_is_the_wealthfolio_id_not_the_content_and_no_id_is_stored(be, env):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        await run_import(w, env=env)
        return await be.store.activities(CAROL, [NATIVE])
    rows = run(go())
    fps = {a.fingerprint for a in rows}
    assert WI.wf_fingerprint(NATIVE, "a-2") in fps
    blob = json.dumps([[a.id, a.fingerprint, a.source, a.note] for a in rows])
    assert ASSET not in blob and all(len(a.source) == len("wealthfolio:") + 10 for a in rows)


# ── expectations, boundary refusals ──────────────────────────────────────────

def test_commit_refuses_without_or_with_wrong_expectations_and_without_the_boundary_file(be, env):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        plan = await plan_of(w, env)
        out = []
        for new, dbt, e in ((None, None, env), (6, 0, env), (7, 1, env), (7, 0, {**env, WI.ENV_BOUNDARIES: ""})):
            try:
                await WI.commit(w.store, CAROL, plan, new, dbt, env=e)
            except WI.WfImportError as x:
                out.append(str(x))
        return out, await be.store.activities(CAROL)
    out, stored = run(go())
    assert len(out) == 4 and stored == [] and "preview" in out[0] and "changed" in out[1] and "boundary" in out[3]


def test_the_boundary_cannot_move_once_recorded(be, env):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        await run_import(w, env=env)
        later = await plan_of(w, env, boundary=date(2026, 8, 1))
        earlier = await plan_of(w, env, boundary=date(2026, 6, 1))
        return later, earlier
    later, earlier = run(go())
    assert any("different boundary" in r for r in later.refusals) and any("different boundary" in r for r in earlier.refusals)
    assert WI.recorded_boundary(NATIVE, env) == BOUNDARY
    with pytest.raises(WI.BoundaryError):
        WI.record_boundary(NATIVE, date(2026, 8, 1), env)


def test_other_rows_before_the_boundary_refuse_the_account(be, env, on):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        await E.create_activity(be.store, CAROL, E.ActivityArgs(account_id=NATIVE, day=date(2026, 3, 3), type="DEPOSIT", amount="1", currency="EUR"))
        return await plan_of(w, env)
    assert any("other rows before the boundary" in r for r in run(go()).refusals)


def test_imported_rows_on_or_after_a_new_boundary_refuse_the_account(be, env):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        await run_import(w, env=env)
        return await plan_of(w, None, boundary=date(2026, 5, 1))
    assert any("on or after the boundary" in r for r in run(go()).refusals)


def test_a_history_boundary_of_the_bank_feed_with_another_date_blocks_the_account(be, env, tmp_path, monkeypatch):
    feed = tmp_path / "feed-boundaries.json"
    feed.write_text(json.dumps({NATIVE: "2026-01-01"}))
    monkeypatch.setenv(B.ENV_FILE, str(feed))

    async def go():
        w = await make_world(be)
        await add_instrument(w)
        return await plan_of(w, env)
    assert any("bank feed" in r for r in run(go()).refusals)
    assert WI.ENV_BOUNDARIES != B.ENV_FILE              # the portfolio never writes the cash feed's file


def test_a_row_on_the_boundary_day_is_native_not_history(be, env):
    async def go():
        fake = FakeWealthfolio({REF: [row("x-1", "2026-06-30", "DEPOSIT", amount=1), row("x-2", "2026-07-01", "DEPOSIT", amount=2)]})
        w = await make_world(be, fake)
        return await plan_of(w, env)
    a = run(go()).accounts[0]
    assert (a.new, a.from_boundary) == (1, 1)


# ── idempotency details ──────────────────────────────────────────────────────

def test_a_change_upstream_is_reported_and_never_overwritten_and_a_removed_row_is_never_voided(be, env):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        await run_import(w, env=env)
        w.fake.acts[REF][0]["amount"] = 9999            # edited in Wealthfolio after the import
        del w.fake.acts[REF][6]                         # a-7 deleted there
        plan = await plan_of(w, env)
        res = await WI.commit(w.store, CAROL, plan, plan.new, plan.doubtful, env=env)
        return plan, res, await be.store.activities(CAROL, [NATIVE])
    plan, res, rows = run(go())
    a = plan.accounts[0]
    assert (a.changed_upstream, a.gone_upstream, a.new, a.present) == (1, 1, 0, 5) and res["added"] == 0
    assert D(9999) not in [r.amount for r in rows] and len(rows) == 7 and not any(r.voided for r in rows)


def test_the_same_wealthfolio_id_twice_is_doubtful_and_never_merged(be, env):
    async def go():
        fake = FakeWealthfolio({REF: [row("z-1", "2026-02-01", "DEPOSIT", amount=10), row("z-1", "2026-02-01", "DEPOSIT", amount=10)]})
        w = await make_world(be, fake)
        plan = await plan_of(w, env)
        res = await WI.commit(w.store, CAROL, plan, 1, 1, env=env)
        return plan, res
    plan, res = run(go())
    assert (plan.new, plan.doubtful, res["added"]) == (1, 1, 1)


def test_rows_without_an_id_use_the_content_with_a_rank_so_two_identical_trades_stay_two(be, env):
    async def go():
        r = row("", "2026-02-01", "DEPOSIT", amount=10)
        w = await make_world(be, FakeWealthfolio({REF: [dict(r), dict(r), row("", "2026-02-02", "DEPOSIT", amount=3)]}))
        plan, res = await run_import(w, env=env)
        again, res2 = await run_import(w, env=env)
        return plan, res, again, res2
    plan, res, again, res2 = run(go())
    assert (plan.new, res["added"], again.new, res2["added"]) == (3, 3, 0, 0)


# ── instruments: review list, ambiguity, creation ────────────────────────────

def test_an_unmapped_instrument_stops_only_its_own_rows_and_the_plan_names_it_by_an_opaque_handle(be, env):
    async def go():
        w = await make_world(be)
        plan, res = await run_import(w, env=env)
        again, res2 = await run_import(w, env=env)
        return plan, res, again, await be.store.activities(CAROL, [NATIVE])
    plan, res, again, rows = run(go())
    a = plan.accounts[0]
    assert (a.new, a.waiting, res["added"], res["waiting_rows"]) == (2, 5, 2, 5)
    assert [r.status for r in plan.review] == ["unresolved"] and plan.review[0].rows == 5 and plan.review[0].handle.startswith("inst-")
    assert {r.type.value for r in rows} == {"DEPOSIT", "WITHDRAWAL"}
    blob = json.dumps(plan.as_dict())
    assert SENTINEL_TICKER not in blob and ISIN_A not in blob and ASSET not in blob and SENTINEL_NAME not in blob
    assert again.accounts[0].waiting == 5


def test_after_the_operator_maps_the_instrument_the_waiting_rows_come_in_on_the_next_run(be, env):
    async def go():
        w = await make_world(be)
        await run_import(w, env=env)
        await add_instrument(w)
        plan, res = await run_import(w, env=env)
        return plan, res
    plan, res = run(go())
    assert (plan.accounts[0].new, plan.accounts[0].present, plan.accounts[0].waiting, res["added"]) == (5, 2, 0, 5)


def test_two_different_instruments_for_one_asset_are_ambiguous_never_picked(be, env):
    async def go():
        from finance_agent.native.portfolio import instruments as INS
        w = await make_world(be)
        a = await INS.create_instrument(w.store, CAROL, currency="EUR", name="First", ticker="ZZAA", exchange_mic="XPAR")
        await INS.map_identifier(w.store, CAROL, a.id, "wealthfolio", ASSET, "")           # the asset id names the first ...
        await INS.create_instrument(w.store, CAROL, currency="EUR", name="Second", isin=ISIN_A)       # ... the ISIN names another
        return await plan_of(w, env)
    plan = run(go())
    assert [r.status for r in plan.review] == ["ambiguous"] and plan.accounts[0].waiting == 5


def test_create_instruments_uses_only_the_identifiers_wealthfolio_states_and_a_rerun_finds_it(be, env):
    async def go():
        w = await make_world(be)
        preview = await plan_of(w, env, create=True)
        before = await be.store.instruments(CAROL)
        plan, res = await run_import(w, env=env, create=True)
        insts = await be.store.instruments(CAROL)
        again = await plan_of(w, env)                      # no flag: the alias now resolves it
        return preview, before, res, insts, again
    preview, before, res, insts, again = run(go())
    assert len(preview.to_create) == 1 and before == [] and res["instruments_created"] == 1 and len(insts) == 1
    assert insts[0].isin == ISIN_A and insts[0].currency == "EUR" and again.accounts[0].present == 7 and again.review == []


def test_an_instrument_without_a_currency_or_with_a_bad_isin_is_not_created(be, env):
    async def go():
        rows = [row("c-1", "2026-02-01", "BUY", quantity=1, unitPrice=5, assetId="wf-x", assetSymbol="NOPE", currency="")]
        rows[0].pop("currency")
        bad = row("c-2", "2026-02-02", "BUY", quantity=1, unitPrice=5, assetId="wf-y", isin="XX0000000009", currency="EUR")
        w = await make_world(be, FakeWealthfolio({REF: [*rows, bad]}))
        return await plan_of(w, env, create=True)
    plan = run(go())
    assert plan.to_create == {} and plan.accounts[0].waiting == 2


# ── field mapping ────────────────────────────────────────────────────────────

def test_mapping_of_each_type_and_the_amount_is_never_counted_twice(be, env):
    def one(r):
        return WI._build(WI.parse_row(r), "acct", "EUR", "ins-1")
    buy = one(row("1", "2026-01-02", "BUY", asset=True, quantity=4, unitPrice=25, fee=2))
    assert (buy.type.value, buy.quantity, buy.unit_price, buy.amount, buy.fee) == ("BUY", 4, 25, 0, 2)      # amount derived by the engine
    from_amount = one(row("1", "2026-01-02", "BUY", asset=True, quantity=4, amount=102, fee=2))
    assert from_amount.unit_price == D(25)                                                                    # amount included the fee
    sell = one(row("1", "2026-01-02", "SELL", asset=True, quantity=4, amount=98, fee=1, tax=1))
    assert sell.unit_price == D(25)
    div = one(row("1", "2026-01-02", "DIVIDEND", asset=True, amount="5.5", tax="2"))
    assert (div.amount, div.tax) == (D("5.5"), D(2))
    fee = one(row("1", "2026-01-02", "FEE", fee="3"))
    assert (fee.type.value, fee.amount, fee.fee) == ("FEE", 3, 0)
    credit = one(row("1", "2026-01-02", "CREDIT", amount=4, subtype="BONUS"))
    assert credit.subtype == "bonus"
    fx = one(row("1", "2026-01-02", "DEPOSIT", amount=4, currency="USD", fxRate="0.9"))
    assert (fx.currency, fx.fx_rate) == ("USD", D("0.9"))
    for bad in (row("1", "2026-01-02", "BUY", asset=True, quantity=0, unitPrice=5), row("1", "2026-01-02", "SPLIT", asset=True),
                row("1", "2026-01-02", "DIVIDEND", asset=True), row("1", "nope", "DEPOSIT", amount=1)):
        with pytest.raises(WI.Skip):
            one(bad)


def test_floats_nans_and_signs_are_handled_like_magnitudes():
    assert WI.parse_row(row("1", "2026-01-02", "WITHDRAWAL", amount=-5.5)).amount == D("5.5")
    for bad in ("NaN", "x", True):
        with pytest.raises(WI.Skip):
            WI.parse_row(row("1", "2026-01-02", "DEPOSIT", amount=bad))


def test_internal_transfers_between_two_imported_accounts_are_paired_and_ambiguous_ones_stay_external(be, env):
    async def go():
        fake = FakeWealthfolio({REF: [row("t-1", "2026-03-01", "TRANSFER_OUT", amount=100),
                                      row("t-3", "2026-03-05", "TRANSFER_OUT", amount=7)],
                                REF2: [dict(row("t-2", "2026-03-01", "TRANSFER_IN", amount=100), accountId=REF2),
                                       dict(row("t-4", "2026-03-05", "TRANSFER_IN", amount=7), accountId=REF2),
                                       dict(row("t-5", "2026-03-05", "TRANSFER_IN", amount=7), accountId=REF2)]},
                             accounts=[{"id": REF, "currency": "EUR"}, {"id": REF2, "currency": "EUR"}])
        w = await make_world(be, fake, two=True)
        plan = await plan_of(w, env, refs=(REF, REF2))
        return plan
    plan = run(go())
    paired = {a.ref: a.paired for a in plan.accounts}
    assert paired == {REF: 1, REF2: 1}
    flows = {r.pair_id is not None for a in plan.accounts for r in a.new_rows}
    assert flows == {True, False}


# ── cost-basis method and currency are proposals ─────────────────────────────

def test_the_cost_basis_method_is_proposed_never_applied_until_confirmed(be, env, on):
    async def go():
        fake = FakeWealthfolio(accounts=[{"id": REF, "currency": "USD", "costBasisMethod": "LIFO"}])
        w = await make_world(be, fake)
        await add_instrument(w)
        plan = await plan_of(w, env)
        await WI.commit(w.store, CAROL, plan, plan.new, plan.doubtful, env=env)
        before = (await be.store.account(CAROL, NATIVE)).cost_basis_method
        res = await WI.apply_method(w.store, CAROL, w.aliases, fake, REF)
        return plan, before, res, (await be.store.account(CAROL, NATIVE)).cost_basis_method
    plan, before, res, after = run(go())
    assert (plan.accounts[0].method, plan.accounts[0].currency) == ("lifo", "USD")
    assert before == CostMethod.FIFO and after == CostMethod.LIFO and res["method"] == "lifo"


def test_an_account_that_states_no_method_proposes_nothing(be, env, on):
    async def go():
        w = await make_world(be)
        await add_instrument(w)
        plan = await plan_of(w, env)
        with pytest.raises(WI.WfImportError):
            await WI.apply_method(w.store, CAROL, w.aliases, w.fake, REF)
        return plan
    assert run(go()).accounts[0].method is None


def test_an_unmapped_wealthfolio_account_is_refused_and_an_unlisted_one_blocks(be, env):
    async def go():
        w = await make_world(be)
        p1 = await plan_of(w, env, refs=("wf-nowhere",))
        await be.account(CAROL, NATIVE2)
        await w.aliases.set(CAROL, "wf-ghost", NATIVE2)
        p2 = await plan_of(w, env, refs=("wf-ghost",))
        return p1, p2
    p1, p2 = run(go())
    assert p1.unmapped == ["wf-nowhere"] and any("does not list" in r for r in p2.refusals)


# ── the REST source is read-only ─────────────────────────────────────────────

def test_the_rest_source_reads_through_a_facade_that_has_no_write_method(be, env):
    async def go():
        fake = FakeWealthfolio()
        raw = RawFakeClient(fake)
        src = WI.RestWealthfolioSource(raw)
        w = await make_world(be, fake)
        await add_instrument(w)
        plan = await WI.build_plan(src, w.store, w.aliases, CAROL, WI.Boundary(BOUNDARY), [REF], env=env)
        await WI.commit(w.store, CAROL, plan, plan.new, plan.doubtful, env=env)
        with pytest.raises(AttributeError):
            await src._wf.put_manual_quote("x")
        with pytest.raises(AttributeError):
            await src._wf.do_import({})
        return raw.writes, plan.new
    writes, new = run(go())
    assert writes == [] and new == 7


def test_a_history_as_long_as_the_read_limit_is_refused_not_cut(monkeypatch):
    monkeypatch.setattr(WI, "READ_LIMIT", 3)
    src = WI.RestWealthfolioSource(RawFakeClient(FakeWealthfolio()))
    with pytest.raises(WI.SourceError):
        run(src.activities(REF))


# ── the command line ─────────────────────────────────────────────────────────

def test_the_cli_refuses_when_the_flag_is_off_and_never_prints_a_private_value(be, env, tmp_path):
    out = []

    async def go():
        w = await make_world(be)
        await add_instrument(w)
        common = ["--person", CAROL, "--boundary", "2026-07-01", "--account", REF]
        off = await WI.run(["preview", *common], source=w.fake, store=be.store, aliases=w.aliases, env={}, out=out.append)
        pv = await WI.run(["preview", *common, "--json"], source=w.fake, store=be.store, aliases=w.aliases, env=env, out=out.append)
        refused = await WI.run(["commit", *common], source=w.fake, store=be.store, aliases=w.aliases, env=env, out=out.append)
        done = await WI.run(["commit", *common, "--expect-new", "7", "--expect-doubtful", "0"], source=w.fake, store=be.store,
                            aliases=w.aliases, env=env, out=out.append)
        noboundary = await WI.run(["alias", "list", "--person", CAROL], source=w.fake, store=be.store, aliases=w.aliases, env=env, out=out.append)
        return off, pv, refused, done, noboundary
    off, pv, refused, done, listing = run(go())
    assert (off, pv, refused, done, listing) == (2, 0, 2, 0, 0)
    blob = "\n".join(out)
    for secret in (SENTINEL_TICKER, SENTINEL_NAME, ISIN_A, ASSET, "a-2", SENTINEL_AMOUNT, "salary"):
        assert secret not in blob


def test_the_review_file_is_written_only_on_request_with_mode_0600(be, env, tmp_path):
    path = tmp_path / "review.json"
    out = []

    async def go():
        w = await make_world(be)
        common = ["--person", CAROL, "--boundary", "2026-07-01", "--account", REF]
        await WI.run(["preview", *common], source=w.fake, store=be.store, aliases=w.aliases, env=env, out=out.append)
        none = path.exists()
        code = await WI.run(["preview", *common, "--review-file", str(path)], source=w.fake, store=be.store, aliases=w.aliases, env=env,
                            out=out.append)
        return none, code
    none, code = run(go())
    assert none is False and code == 1 and oct(path.stat().st_mode & 0o777) == "0o600"
    saved = json.loads(path.read_text())
    assert saved[0]["ticker"] == SENTINEL_TICKER and SENTINEL_TICKER not in "\n".join(out)


def test_a_future_boundary_is_refused_by_the_cli(be, env):
    out = []

    async def go():
        w = await make_world(be)
        return await WI.run(["preview", "--person", CAROL, "--boundary", "2027-01-01", "--account", REF], source=w.fake, store=be.store,
                            aliases=w.aliases, env=env, out=out.append, today=TODAY)
    assert run(go()) == 2 and "future" in out[-1]


def test_the_boundaries_file_is_read_from_the_environment_and_is_not_the_bank_feeds_file(be, tmp_path, monkeypatch):
    path = tmp_path / "portfolio-boundaries.json"
    monkeypatch.setenv("FINANCE_PORTFOLIO_BOUNDARIES_FILE", str(path))
    monkeypatch.delenv(B.ENV_FILE, raising=False)
    WI.record_boundary(NATIVE, BOUNDARY)
    assert WI.recorded_boundary(NATIVE) == BOUNDARY and B.boundary_for(NATIVE) is None
    assert oct(path.stat().st_mode & 0o777) == "0o600"
