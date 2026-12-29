# SPDX-License-Identifier: MPL-2.0
"""Changing the venue of an instrument: listing, price rows, coverage and ticker alias re-keyed as one unit, on both store backends.
Invented person, ISIN and prices only."""
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest
from portfolio_store_support import D, make_backend, run

from finance_agent.native.portfolio import cli
from finance_agent.native.portfolio import instruments as INS
from finance_agent.native.portfolio.store import CoverageRow, Instrument, PortfolioError, StoredPrice, listing_key
from finance_agent.native.portfolio.types import PriceKind, PricePoint

CAROL = "carol"
FUND = "ZZ000TEST024"


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


def price(listing, day, close="11.5", person="", source="csv_import"):
    return StoredPrice(PricePoint(listing, day, D(close), "EUR", False, source, PriceKind.PROVIDER if not person else PriceKind.MANUAL),
                       datetime(2026, 12, 1, tzinfo=timezone.utc), person=person)


async def fund(be, mic="XSTU", prices=3):
    inst = await INS.create_instrument(be.store, CAROL, currency="EUR", name="Nova Cash Fund", isin=FUND, ticker=FUND, exchange_mic=mic,
                                       kind="fund")
    await be.store.put_prices([price(inst.listing, date(2026, 12, 1 + n)) for n in range(prices)])
    await be.store.add_coverage(CoverageRow(inst.listing, date(2026, 12, 1), date(2026, 12, 3), "csv_import", "ok"))
    return inst


def test_dry_run_reports_and_writes_nothing(be):
    async def go():
        inst = await fund(be)
        plan = await INS.set_venue(be.store, CAROL, inst.id, "xfra")
        return inst, plan, await be.store.instrument(CAROL, inst.id), await be.store.prices(inst.listing, date.min, date.max, CAROL)
    inst, plan, after, rows = run(go())
    assert (plan.old_listing, plan.new_listing, plan.prices, plan.coverage) == (f"{FUND}@XSTU", f"{FUND}@XFRA", 3, 1)
    assert after.listing == f"{FUND}@XSTU" and len(rows) == 3


def test_apply_rekeys_everything_and_the_undo_restores_it(be):
    async def go():
        inst = await fund(be)
        await INS.set_venue(be.store, CAROL, inst.id, "XFRA", apply=True)
        mid = await be.store.instrument(CAROL, inst.id)
        moved = await be.store.prices(f"{FUND}@XFRA", date.min, date.max, CAROL)
        left = await be.store.prices(f"{FUND}@XSTU", date.min, date.max, CAROL)
        cov = (await be.store.coverage(f"{FUND}@XFRA"), await be.store.coverage(f"{FUND}@XSTU"))
        alias = (await be.store.find_alias(CAROL, "ticker", FUND, "XFRA"), await be.store.find_alias(CAROL, "ticker", FUND, "XSTU"))
        again = await INS.set_venue(be.store, CAROL, inst.id, "XFRA", apply=True)          # idempotent
        await INS.set_venue(be.store, CAROL, inst.id, "XSTU", apply=True)                  # the undo
        back = await be.store.instrument(CAROL, inst.id)
        return mid, moved, left, cov, alias, again, back, await be.store.prices(inst.listing, date.min, date.max, CAROL), inst
    mid, moved, left, cov, alias, again, back, restored, inst = run(go())
    assert (mid.exchange_mic, mid.listing) == ("XFRA", f"{FUND}@XFRA") and mid.id == inst.id
    assert len(moved) == 3 and all(p.point.listing == f"{FUND}@XFRA" for p in moved) and left == []
    assert len(cov[0]) == 1 and cov[0][0].key == f"{FUND}@XFRA" and cov[1] == []
    assert alias == (inst.id, None) and not again.changes
    assert back.listing == inst.listing and len(restored) == 3


def test_the_close_values_do_not_change(be):
    async def go():
        inst = await fund(be)
        before = [p.point.close for p in await be.store.prices(inst.listing, date.min, date.max, CAROL)]
        await INS.set_venue(be.store, CAROL, inst.id, "XFRA", apply=True)
        return before, [p.point.close for p in await be.store.prices(f"{FUND}@XFRA", date.min, date.max, CAROL)]
    before, after = run(go())
    assert before == after == [D("11.5")] * 3


def test_a_target_with_prices_or_held_by_another_instrument_is_refused(be):
    async def go():
        inst = await fund(be)
        await be.store.put_prices([price(f"{FUND}@XFRA", date(2026, 12, 9))])
        with pytest.raises(PortfolioError):
            await INS.set_venue(be.store, CAROL, inst.id, "XFRA", apply=True)
        rival = Instrument("ins-rival", CAROL, "EUR", kind="fund", name="Luna Fund", ticker=FUND, exchange_mic="XETR")
        await be.store.save_instrument(replace(rival, listing=listing_key(rival)))
        with pytest.raises(PortfolioError):                       # the listing of the rival is not available
            await INS.set_venue(be.store, CAROL, inst.id, "XETR", apply=True)
        return await be.store.instrument(CAROL, inst.id)
    after = run(go())
    assert after.exchange_mic == "XSTU"


def test_bad_input_is_refused_and_a_manual_instrument_has_no_venue(be):
    async def go():
        inst = await fund(be)
        man = replace(Instrument("ins-man", CAROL, "EUR", quote_mode="manual", kind="manual", name="Nova Flat"), listing="inst:ins-man")
        await be.store.save_instrument(man)
        for iid, mic in ((inst.id, "XF"), (inst.id, "XFRA1"), ("ins-man", "XFRA"), ("ins-nope", "XFRA")):
            with pytest.raises(PortfolioError):
                await INS.set_venue(be.store, CAROL, iid, mic, apply=True)
    run(go())


def test_a_listing_held_by_another_person_is_not_stolen(be):
    async def go():
        inst = await fund(be)
        other = Instrument("ins-dave", "dave", "EUR", kind="fund", isin=FUND, ticker=FUND, exchange_mic="XFRA")
        await be.store.save_instrument(replace(other, listing=listing_key(other)))
        with pytest.raises(PortfolioError):
            await INS.set_venue(be.store, CAROL, inst.id, "XFRA", apply=True)
    run(go())


def test_the_cli_dry_run_then_apply(be, monkeypatch):
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_PG_DSN", "postgresql://fake")
    lines = []
    async def go():
        inst = await fund(be)
        env = dict(__import__("os").environ)
        a = ["instrument", "venue", "--person", CAROL, "--instrument", inst.id, "--mic", "XFRA"]
        rc1 = await cli.run(a, store=be.store, out=lines.append, env=env)
        mid = (await be.store.instrument(CAROL, inst.id)).exchange_mic
        rc2 = await cli.run(a + ["--apply"], store=be.store, out=lines.append, env=env)
        rc3 = await cli.run(["instrument", "venue", "--person", CAROL, "--instrument", inst.id, "--mic", "bad"], store=be.store, out=lines.append, env=env)
        return rc1, rc2, rc3, mid, (await be.store.instrument(CAROL, inst.id)).exchange_mic
    rc1, rc2, rc3, mid, end = run(go())
    assert (rc1, rc2, rc3, mid, end) == (0, 0, 2, "XSTU", "XFRA")
    assert '"applied": false' in lines[0] and '"applied": true' in lines[1] and '"prices": 3' in lines[1] and '"moved": {"aliases": 1, "coverage": 1, "prices": 3}' in lines[1]
