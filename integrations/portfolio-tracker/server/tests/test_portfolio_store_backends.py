# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P3: the portfolio store, on BOTH backends (memory twin and Postgres through a fake driver).
Invented people (carol, dave), tickers and amounts only."""
from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from portfolio_store_support import AT, D, make_backend, run

from finance_agent.native.portfolio import store as PS
from finance_agent.native.portfolio.lots import effective
from finance_agent.native.portfolio.store import (CoverageRow, DerivedAccount, Instrument, PortfolioAccount, PortfolioError,
                                                   SplitEvent, StoredFx, StoredPrice, merge_coverage)
from finance_agent.native.portfolio.types import (Activity, ActivityType, CostMethod, FxPoint, PriceKind, PricePoint,
                                                  with_fingerprints)
from finance_agent.market.registry import MarketSettings

CAROL, DAVE = "carol", "dave"


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


def act(account, day, typ, inst=None, qty="0", price="0", amount="0", **kw):
    return Activity(id="", account_id=account, day=day, type=typ, instrument=inst, quantity=D(qty), unit_price=D(price),
                    amount=D(amount), currency=kw.pop("currency", "EUR"), **kw)


def fp(rows):
    return [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(rows)]


def test_adding_the_same_activities_twice_inserts_them_once_and_two_identical_trades_stay_two(be):
    async def go():
        await be.account(CAROL, "acc-1")
        rows = fp([act("acc-1", date(2026, 3, 2), ActivityType.BUY, "ins-a", "10", "5", "50"),
                   act("acc-1", date(2026, 3, 2), ActivityType.BUY, "ins-a", "10", "5", "50")])
        first = await be.store.add_activities(CAROL, "acc-1", rows)
        again = await be.store.add_activities(CAROL, "acc-1", rows)
        got = await be.store.activities(CAROL, ["acc-1"])
        return first, again, got
    first, again, got = run(go())
    assert first == (2, 0) and again == (0, 2) and len(got) == 2
    assert got[0].quantity == Decimal("10") and got[0].unit_price == Decimal("5") and got[0].fingerprint != got[1].fingerprint


def test_a_row_without_fingerprint_or_for_another_account_is_refused(be):
    async def go():
        await be.account(CAROL, "acc-1")
        await be.account(CAROL, "acc-2")
        a = act("acc-1", date(2026, 3, 2), ActivityType.DEPOSIT, amount="100")
        with pytest.raises(PortfolioError):
            await be.store.add_activities(CAROL, "acc-1", [replace(a, id="x")])
        with pytest.raises(PortfolioError):
            await be.store.add_activities(CAROL, "acc-2", fp([a]))
    run(go())


def test_money_keeps_its_decimals_and_is_quantised_like_the_column(be):
    async def go():
        await be.account(CAROL, "acc-1")
        a = fp([act("acc-1", date(2026, 3, 2), ActivityType.BUY, "ins-a", "0.123456789", "12.3456789012", "1.52", fx_rate=D("1.0987654321987"))])
        await be.store.add_activities(CAROL, "acc-1", a)
        return (await be.store.activities(CAROL))[0]
    got = run(go())
    assert got.quantity == Decimal("0.12345679") and got.unit_price == Decimal("12.34567890") and got.amount == Decimal("1.52000000")
    assert got.fx_rate == Decimal("1.098765432199") and isinstance(got.quantity, Decimal)


def test_each_person_sees_only_their_own_rows_and_cannot_write_into_anothers_account(be):
    async def go():
        await be.account(CAROL, "acc-c")
        await be.account(DAVE, "acc-d")
        rows = fp([act("acc-c", date(2026, 3, 2), ActivityType.DEPOSIT, amount="100")])
        await be.store.add_activities(CAROL, "acc-c", rows)
        await be.store.save_instrument(Instrument("ins-c", CAROL, "EUR", ticker="ZZAA", exchange_mic="XETR"))
        with pytest.raises(PortfolioError):
            await be.store.add_activities(DAVE, "acc-c", rows)                           # not his account
        with pytest.raises(PortfolioError):
            await be.store.save_account(PortfolioAccount("acc-c", DAVE))                 # cannot take it over
        with pytest.raises(PortfolioError):
            await be.store.save_account(PortfolioAccount("acc-unknown", DAVE))
        with pytest.raises(PortfolioError):
            await be.store.save_instrument(Instrument("ins-c", DAVE, "EUR"))             # cannot overwrite her instrument
        with pytest.raises(PortfolioError):
            await be.store.void(DAVE, rows[0].id)
        return (await be.store.activities(DAVE), await be.store.instruments(DAVE), await be.store.accounts(DAVE),
                await be.store.activity(DAVE, rows[0].id), await be.store.instrument(DAVE, "ins-c"), await be.store.accounts(CAROL))
    acts, insts, accts, one, inst, carol_accts = run(go())
    assert acts == [] and insts == [] and [a.account_id for a in accts] == ["acc-d"] and one is None and inst is None
    assert [a.account_id for a in carol_accts] == ["acc-c"]


def test_an_account_must_be_the_persons_own_investment_account(be):
    async def go():
        if be.native is not None:
            from finance_agent.native.model import StoredAccount
            await be.native.save_account(StoredAccount(id="acc-bank", person=CAROL, name="Bank", kind="bank"))
        else:
            be.pg.native_accounts["acc-bank"] = (CAROL, "bank")
        with pytest.raises(PortfolioError):
            await be.store.save_account(PortfolioAccount("acc-bank", CAROL))
    run(go())


def test_a_correction_is_a_new_row_the_old_one_stays_and_the_engine_ignores_it(be):
    async def go():
        await be.account(CAROL, "acc-1")
        old = fp([act("acc-1", date(2026, 3, 2), ActivityType.DEPOSIT, amount="100")])[0]
        await be.store.add_activities(CAROL, "acc-1", [old])
        new = fp([act("acc-1", date(2026, 3, 2), ActivityType.DEPOSIT, amount="120")])[0]
        await be.store.supersede(CAROL, old.id, new)
        rows = await be.store.activities(CAROL, ["acc-1"])
        await be.store.void(CAROL, new.id)
        voided = await be.store.activities(CAROL, ["acc-1"])
        return old, new, rows, voided, await be.store.account(CAROL, "acc-1")
    old, new, rows, voided, acct = run(go())
    assert len(rows) == 2 and {r.id for r in rows} == {old.id, new.id}
    assert [r.id for r in effective(rows)] == [new.id] and next(r for r in rows if r.id == new.id).supersedes == old.id
    assert [r.id for r in effective(voided)] == [old.id]          # voiding a correction brings the original back (P1's rule)
    assert acct.dirty_from == date(2026, 3, 2)


def test_the_recompute_watermark_only_moves_earlier(be):
    async def go():
        await be.account(CAROL, "acc-1")
        await be.store.mark_dirty(CAROL, "acc-1", date(2026, 5, 1))
        await be.store.mark_dirty(CAROL, "acc-1", date(2026, 6, 1))
        a = (await be.store.account(CAROL, "acc-1")).dirty_from
        await be.store.mark_dirty(CAROL, "acc-1", date(2026, 4, 1))
        b = (await be.store.account(CAROL, "acc-1")).dirty_from
        await be.store.clear_dirty(CAROL, "acc-1")
        return a, b, (await be.store.account(CAROL, "acc-1")).dirty_from
    assert run(go()) == (date(2026, 5, 1), date(2026, 4, 1), None)


def test_an_identifier_names_one_instrument_per_person_and_another_person_may_reuse_it(be):
    async def go():
        for p in (CAROL, DAVE):
            await be.store.save_instrument(Instrument(f"ins-{p}-1", p, "EUR", ticker="ZZAA", exchange_mic="XETR"))
            await be.store.save_instrument(Instrument(f"ins-{p}-2", p, "EUR", ticker="ZZBB", exchange_mic="XETR"))
            await be.store.add_alias(p, f"ins-{p}-1", "isin", "XX0000000000")
        await be.store.add_alias(CAROL, "ins-carol-1", "isin", "XX0000000000")             # idempotent
        with pytest.raises(PortfolioError):
            await be.store.add_alias(CAROL, "ins-carol-2", "isin", "XX0000000000")        # already names another one
        with pytest.raises(PortfolioError):
            await be.store.add_alias(CAROL, "ins-dave-1", "ticker", "ZZAA")                 # not hers
        # the same ISIN on two exchanges is two listings of one fund: the mic is part of the key
        await be.store.add_alias(CAROL, "ins-carol-1", "ticker", "ZZAA", "XETR")
        await be.store.add_alias(CAROL, "ins-carol-2", "ticker", "ZZAA", "XPAR")
        return (await be.store.find_alias(CAROL, "isin", "XX0000000000"), await be.store.find_alias(DAVE, "isin", "XX0000000000"),
                await be.store.find_alias(CAROL, "ticker", "ZZAA", "XPAR"), await be.store.find_alias(CAROL, "ticker", "ZZAA", "XETR"))
    assert run(go()) == ("ins-carol-1", "ins-dave-1", "ins-carol-2", "ins-carol-1")


def test_a_manual_quote_wins_the_day_belongs_to_its_owner_and_a_later_one_is_the_latest_price(be):
    def pp(day, close, kind=PriceKind.PROVIDER, src="yahoo", adjusted=False):
        return PricePoint("ZZAA@XETR", day, D(close), "EUR", adjusted, src, kind)

    async def go():
        await be.store.put_prices([StoredPrice(pp(date(2026, 3, 2), "10"), AT), StoredPrice(pp(date(2026, 3, 3), "11"), AT)])
        await be.store.put_prices([StoredPrice(pp(date(2026, 3, 3), "99", PriceKind.MANUAL, "manual"), AT, person=CAROL),
                                   StoredPrice(pp(date(2026, 3, 9), "13", PriceKind.MANUAL, "manual"), AT, person=CAROL)])
        with pytest.raises(PortfolioError):
            await be.store.put_prices([StoredPrice(pp(date(2026, 3, 4), "1", PriceKind.MANUAL, "manual"), AT)])   # needs an owner
        a = await be.store.prices("ZZAA@XETR", date(2026, 3, 1), date(2026, 3, 31), CAROL)
        b = await be.store.prices("ZZAA@XETR", date(2026, 3, 1), date(2026, 3, 31), DAVE)
        return a, b, await be.store.last_price_before("ZZAA@XETR", date(2026, 3, 20), CAROL), await be.store.last_price_before("ZZAA@XETR", date(2026, 3, 20), DAVE)
    a, b, lc, ld = run(go())
    assert [(p.point.day.day, str(p.point.close), p.point.kind.value) for p in a] == [
        (2, "10.00000000", "provider"), (3, "99.00000000", "manual"), (3, "11.00000000", "provider"), (9, "13.00000000", "manual")]
    assert [str(p.point.close) for p in b] == ["10.00000000", "11.00000000"]               # dave never sees her manual quotes
    assert lc.point.close == D(13) and ld.point.close == D(11)


def test_fx_rows_and_coverage_rows_round_trip_and_merge(be):
    async def go():
        await be.store.put_fx([StoredFx(FxPoint("EUR", "USD", date(2026, 3, d), D("1.0850"), "ecb"), AT) for d in (2, 3)])
        fx = await be.store.fx("EUR", "USD", date(2026, 3, 1), date(2026, 3, 31))
        for a, b, st in ((1, 10, "ok"), (11, 15, "no_data"), (20, 25, "ok")):
            await be.store.add_coverage(CoverageRow("ZZAA@XETR", date(2026, 3, a), date(2026, 3, b), "yahoo", st, AT))
        return fx, await be.store.coverage("ZZAA@XETR")
    fx, cov = run(go())
    assert [f.point.rate for f in fx] == [D("1.085")] * 2
    assert [(a.day, b.day) for a, b, _ in merge_coverage(cov)] == [(1, 15), (20, 25)]


def test_market_settings_round_trip_for_the_registry(be):
    st = MarketSettings(priority={"yahoo": 5}, enabled={"finnhub": False}, preferred_kind={"fx": "ecb"}, preferred_instrument={"ZZAA@XETR": "yahoo"})
    async def go():
        await be.store.save_market_settings(st)
        got = await be.store.market_settings()
        await be.store.save_market_settings(MarketSettings())
        return got, await be.store.market_settings()
    got, empty = run(go())
    assert got.priority == {"yahoo": 5} and got.enabled == {"finnhub": False} and got.preferred_kind == {"fx": "ecb"}
    assert got.preferred_instrument == {"ZZAA@XETR": "yahoo"} and empty.to_rows() == []


def test_split_events_are_per_person(be):
    async def go():
        await be.store.add_split(CAROL, SplitEvent("ins-a", date(2026, 5, 4), D(4)))
        await be.store.add_split(CAROL, SplitEvent("ins-a", date(2026, 5, 4), D(4)))
        return await be.store.split_events(CAROL), await be.store.split_events(DAVE)
    c, d = run(go())
    assert [(s.day, s.ratio) for s in c] == [(date(2026, 5, 4), D(4))] and d == []


def test_the_unresolved_identifiers_are_kept_per_person_until_cleared(be):
    async def go():
        await be.store.save_unresolved(CAROL, "isin", "XX0000000000", "", [{"symbol": "ZZAA.DE"}, {"symbol": "ZZAA.AS"}])
        a = await be.store.unresolved(CAROL)
        b = await be.store.unresolved(DAVE)
        await be.store.clear_unresolved(CAROL, "isin", "XX0000000000")
        return a, b, await be.store.unresolved(CAROL)
    a, b, c = run(go())
    assert a[0]["value"] == "XX0000000000" and len(a[0]["candidates"]) == 2 and b == [] and c == []


def test_derived_rows_are_replaced_whole_or_from_a_day_and_can_be_dropped(be):
    from finance_agent.native.portfolio.types import Disposal, DisposalKind, Lot, PositionDay, Side, SnapshotDay, ValueStatus

    def snap(d):
        return SnapshotDay("acc-1", date(2026, 3, d), {"EUR": D(10)}, D(10), D(5), D(15), D(15), D(0), ValueStatus.FRESH)

    def pos(d):
        return PositionDay("acc-1", "ins-a", date(2026, 3, d), D(2), D(10), D(10), "EUR", D(12), D(12), ValueStatus.FRESH, D(6), date(2026, 3, d))
    lot = Lot("l1", "acc-1", "ins-a", date(2026, 3, 1), D(2), D(2), D(5), D(10), D(10), D(0), Side.LONG, "act-1", "EUR", D(1))
    disp = Disposal("d1", "l1", "act-2", "acc-1", "ins-a", date(2026, 3, 3), DisposalKind.SALE, D(1), D(5), D(5), D(7), D(7), D(2), D(2), currency="EUR")

    async def go():
        await be.account(CAROL, "acc-1")
        await be.store.replace_derived(CAROL, "acc-1", DerivedAccount([lot], [disp], [pos(1), pos(2), pos(3)], [snap(1), snap(2), snap(3)]))
        await be.store.replace_derived(CAROL, "acc-1", DerivedAccount([lot], [disp], [pos(2), pos(3)], [replace(snap(2), total_value=D(99)), snap(3)]), date(2026, 3, 2))
        a = (await be.store.snapshots(CAROL, "acc-1"), await be.store.positions(CAROL, "acc-1"), await be.store.lots(CAROL, "acc-1"),
             await be.store.disposals(CAROL, "acc-1"), await be.store.snapshots(DAVE, "acc-1"))
        await be.store.drop_derived(CAROL, "acc-1")
        return a, await be.store.snapshots(CAROL, "acc-1"), await be.store.lots(CAROL, "acc-1"), (await be.store.account(CAROL, "acc-1")).dirty_from
    (snaps, poss, lots, disps, dave), after, lots_after, dirty = run(go())
    assert [s.total_value for s in snaps] == [D(15), D(99), D(15)] and len(poss) == 3 and lots[0] == lot and disps[0].realised == D(2)
    assert dave == [] and after == [] and lots_after == [] and dirty is not None


def test_the_schema_is_applied_by_the_owner_and_the_memory_twin_counts_it(be):
    run(be.store.ensure_schema())
    run(be.store.ensure_schema())                                                       # idempotent: safe at every start
    if be.name == "memory":
        assert be.store.schema_ensured == 2
    else:
        assert be.pg.schema_runs == 2 and [sql for sql, _ in be.pg.executed[-8:]] == [
            PS.SCHEMA_PORTFOLIO_FILE.read_text(encoding="utf-8"), PS.SCHEMA_SCALE_FILE.read_text(encoding="utf-8"), PS.SCHEMA_CLASS_FILE.read_text(encoding="utf-8"),
            PS.SCHEMA_MATCH_FILE.read_text(encoding="utf-8")] * 2


def test_cost_method_is_kept_on_the_account(be):
    async def go():
        await be.account(CAROL, "acc-1", cost_basis_method=CostMethod.HIFO, opened_on=date(2026, 1, 5), tax_wrapper="")
        return await be.store.account(CAROL, "acc-1")
    a = run(go())
    assert a.cost_basis_method == CostMethod.HIFO and a.opened_on == date(2026, 1, 5) and a.base_currency == "EUR"
