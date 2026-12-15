# SPDX-License-Identifier: MPL-2.0
"""SPEC 942, slice P3: the price and FX data layer. Providers are scripted fakes that reach the wire counter like a real one, or
the real Yahoo/ECB adapters over `httpx.MockTransport`: never a live call. Invented tickers, accounts and amounts only."""
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
from market_p2 import Net, install, ok
from portfolio_store_support import D, make_backend, run
from test_portfolio_store_schema import LedgerDb

from finance_agent.market import core
from finance_agent.market import registry as R
from finance_agent.market.budget import MemoryMarketLedger
from finance_agent.market.providers import builtin
from finance_agent.native.portfolio import pricesync as PSY
from finance_agent.native.portfolio import recompute as RC
from finance_agent.native.portfolio.store import (Instrument, PgMarketLedger, StoredPrice, listing_key)
from finance_agent.native.portfolio.types import Activity, ActivityType, PriceKind, PricePoint, ValueStatus, with_fingerprints

CAROL, DAVE = "carol", "dave"
L = "ZZAA@XETR"


def utc(y, m, d, h=12):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Scripted(R.QuoteProvider):
    """A provider that answers from a script of {day: close} dicts (one per call), reaching the wire counter like a real one."""

    def __init__(self, pid="fake", script=None, adjusted=True, kinds=(R.EQUITY, R.ETF), prio=10, fail=None):
        self.id, self.label, self.default_priority = pid, pid, prio
        self.capabilities = R.Capabilities(frozenset(kinds))
        self.script, self.adjusted, self.asked, self.fail = list(script or []), adjusted, [], fail

    async def quote_range(self, listing, start, end):
        core.http().requests_by[self.id] = core.http().requests_by.get(self.id, 0) + 1
        self.asked.append((listing.symbol, start, end))
        if self.fail:
            raise self.fail
        data = self.script.pop(0) if len(self.script) > 1 else (self.script[0] if self.script else {})
        if isinstance(data, BaseException):
            raise data
        if isinstance(data, R.PriceBatch):
            return data
        batch = R.PriceBatch(R.PricePoint(listing.key, d, D(c), "EUR", self.adjusted, self.id, "provider") for d, c in data.items())
        return batch


def reg(*provs, ledger=None, clock=None, settings=None):
    return R.Registry(provs, ledger=ledger if ledger is not None else MemoryMarketLedger(), clock=clock or Clock(),
                      settings=settings, resolver=R.SymbolResolver({"mics": {"XETR": {p.id: ".DE" for p in provs}}}))


@pytest.fixture(autouse=True)
def _net(monkeypatch):
    net = Net()
    install(net)
    for name in ("yahoo", "ecb", "fake", "second"):
        monkeypatch.setitem(core.LIMITS, name, core.Limits(0.0, 5.0, 0))
    return net


def act(account, day, typ, inst=None, qty="0", price="0", amount="0", **kw):
    return Activity(id="", account_id=account, day=day, type=typ, instrument=inst, quantity=D(qty), unit_price=D(price), amount=D(amount),
                    currency=kw.pop("currency", "EUR"), **kw)


async def world(be, person=CAROL, acct="acc-1", ticker="ZZAA", inst_id="ins-a", extra=()):
    await be.account(person, acct)
    inst = Instrument(inst_id, person, "EUR", kind="etf", ticker=ticker, exchange_mic="XETR")
    inst = replace(inst, listing=listing_key(inst))
    await be.store.save_instrument(inst)
    rows = [act(acct, date(2026, 3, 2), ActivityType.DEPOSIT, amount="5000"),
            act(acct, date(2026, 3, 2), ActivityType.BUY, inst_id, "10", "100", "1000"),
            *extra]
    rows = [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(rows)]
    await be.store.add_activities(person, acct, rows)
    return inst


def split_act(acct="acc-1", inst="ins-a"):
    return act(acct, date(2026, 4, 1), ActivityType.SPLIT, inst, split_ratio=D(2))


@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


def days(a, b, close, step=1):
    out, d = {}, a
    while d <= b:
        if d.weekday() < 5:
            out[d] = close
        d += timedelta(days=step)
    return out


# ── unadjusted prices from the split history ─────────────────────────────────

def test_a_split_recorded_by_the_person_gives_continuous_as_traded_prices_whatever_the_fetch_order(be):
    """10 shares at 100, a 2-for-1 split on 1 April: 20 shares at 50. A provider returns SPLIT-ADJUSTED closes: rows fetched before
    the split are raw, rows fetched after are halved. The engine reads as-traded prices, so the value must not move on split day."""
    async def go():
        await world(be, extra=[split_act()])
        before = {**days(date(2026, 3, 2), date(2026, 3, 19), 100)}                    # fetched on 20 March, before the split
        after = {**days(date(2026, 3, 20), date(2026, 3, 31), 50), **days(date(2026, 4, 1), date(2026, 4, 10), 50)}   # fetched on 10 April
        p = Scripted(script=[before, after])
        sync1 = PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 20))
        sync2 = PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 4, 10))
        r1 = await sync1.run(CAROL, date(2026, 3, 20))
        r2 = await sync2.run(CAROL, date(2026, 4, 10))
        rep = await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 10))
        snaps = {s.day: s for s in await be.store.snapshots(CAROL, "acc-1")}
        return r1, r2, rep, snaps, p
    r1, r2, rep, snaps, p = run(go())
    assert [o.status for o in r1.outcomes] == ["ok"] and [o.status for o in r2.outcomes] == ["ok"]
    for d in (date(2026, 3, 16), date(2026, 3, 20), date(2026, 3, 31), date(2026, 4, 1), date(2026, 4, 2), date(2026, 4, 10)):
        assert snaps[d].positions_value == D(1000), d                               # 10 x 100 before, 20 x 50 after
        assert snaps[d].status in (ValueStatus.FRESH, ValueStatus.CARRIED) and "adjusted_mix" not in snaps[d].flags
    assert rep.issues == {} and rep.no_price == 0 and rep.suspect == 0


def test_a_full_rebackfill_after_the_split_gives_the_same_values(be):
    async def go():
        await world(be, extra=[split_act()])
        everything = {**days(date(2026, 3, 2), date(2026, 3, 31), 50), **days(date(2026, 4, 1), date(2026, 4, 10), 50)}   # all halved: fetched after
        p = Scripted(script=[everything])
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 4, 10)).run(CAROL, date(2026, 4, 10))
        await RC.recompute_account(be.store, CAROL, "acc-1", date(2026, 4, 10))
        return {s.day: s.positions_value for s in await be.store.snapshots(CAROL, "acc-1")}
    snaps = run(go())
    assert {snaps[d] for d in snaps if date(2026, 3, 3) <= d <= date(2026, 4, 10)} == {D(1000)}


def test_unadjust_applies_only_the_splits_after_the_day_and_known_when_the_row_was_fetched():
    def row(day, close, fetched, adjusted=True):
        return StoredPrice(PricePoint(L, day, D(close), "EUR", adjusted, "yahoo"), fetched)
    splits = [(date(2026, 4, 1), D(2)), (date(2026, 6, 1), D("0.1"))]               # a 2:1, then a 1:10 reverse split
    assert PSY.unadjust(row(date(2026, 3, 1), 50, utc(2026, 4, 10)), splits) == D(100)       # after the first, before the second
    assert PSY.unadjust(row(date(2026, 3, 1), 50, utc(2026, 3, 20)), splits) == D(50)        # fetched before any split: raw
    assert PSY.unadjust(row(date(2026, 3, 1), 5, utc(2026, 6, 20)), splits) == D("1.0")      # both known: x2 then x0.1
    assert PSY.unadjust(row(date(2026, 4, 1), 50, utc(2026, 6, 20)), splits) == D("5.0")      # on the split day itself: not adjusted for it
    assert PSY.unadjust(row(date(2026, 3, 1), 100, utc(2026, 4, 10), adjusted=False), splits) == D(100)   # a raw row never changes


def test_the_same_split_recorded_in_two_accounts_counts_once(be):
    async def go():
        await world(be, extra=[split_act()])
        await be.account(CAROL, "acc-2")
        await be.store.add_activities(CAROL, "acc-2", [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints([split_act("acc-2")])])
        await be.store.add_split(CAROL, __import__("finance_agent.native.portfolio.store", fromlist=["SplitEvent"]).SplitEvent("ins-a", date(2026, 4, 1), D(2)))
        return await PSY.split_history(be.store, CAROL), await PSY.split_history(be.store, DAVE)
    mine, his = run(go())
    assert mine == {"ins-a": [(date(2026, 4, 1), D(2))]} and his == {}


def test_a_big_move_is_kept_and_flagged_suspect_but_a_recorded_split_does_not_trip_it(be):
    async def go():
        await world(be, extra=[split_act()])
        p = Scripted(script=[{**days(date(2026, 3, 2), date(2026, 3, 31), 50), **days(date(2026, 4, 1), date(2026, 4, 10), 50)}])
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 4, 10)).run(CAROL, date(2026, 4, 10))
        recorded = await PSY.load_book(be.store, CAROL)
        # a data error: one close 70 % below its neighbours, never rewritten
        await be.store.put_prices([StoredPrice(PricePoint(L, date(2026, 4, 13), D(15), "EUR", False, "yahoo"), utc(2026, 4, 13)),
                                   StoredPrice(PricePoint(L, date(2026, 4, 14), D(51), "EUR", False, "yahoo"), utc(2026, 4, 14))])
        flagged = await PSY.load_book(be.store, CAROL)
        return recorded, flagged
    recorded, flagged = run(go())
    assert recorded.suspect == [] and flagged.suspect == [("ins-a", date(2026, 4, 13)), ("ins-a", date(2026, 4, 14))]
    assert flagged.prices.on("ins-a", date(2026, 4, 13)).close == D(15)            # kept as received


def test_the_suspect_flag_is_each_readers_own_the_shared_rows_carry_nobodys_split_history(be):
    """Carol recorded the split, dave did not; whoever ran the sync, each reads the right flags."""
    async def go():
        await world(be, extra=[split_act()])
        await world(be, person=DAVE, acct="acc-d", inst_id="ins-d")
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 19), 100), {**days(date(2026, 3, 20), date(2026, 3, 31), 50), **days(date(2026, 4, 1), date(2026, 4, 10), 50)}])
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 20)).run(DAVE, date(2026, 3, 20))      # DAVE syncs
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 4, 10)).run(DAVE, date(2026, 4, 10))
        return await PSY.load_book(be.store, CAROL), await PSY.load_book(be.store, DAVE)
    carol, dave = run(go())
    assert carol.suspect == [] and dave.suspect == [("ins-d", date(2026, 3, 20))]


def test_an_unrecorded_split_is_exactly_what_the_suspect_flag_surfaces(be):
    async def go():
        await world(be)                                                            # the person did NOT record the split
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 19), 100), {**days(date(2026, 3, 20), date(2026, 3, 31), 50), **days(date(2026, 4, 1), date(2026, 4, 10), 50)}])
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 20)).run(CAROL, date(2026, 3, 20))
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 4, 10)).run(CAROL, date(2026, 4, 10))
        return await PSY.load_book(be.store, CAROL)
    book = run(go())
    assert ("ins-a", date(2026, 3, 20)) in book.suspect                            # 100 -> 50 on an UNRECORDED split: shown, not hidden
    assert book.prices.on("ins-a", date(2026, 3, 20)).close == D(50)               # and never silently rewritten


def test_the_threshold_comes_from_the_installer(monkeypatch):
    monkeypatch.setenv("FINANCE_PORTFOLIO_SUSPECT_PCT", "10")
    assert PSY.suspect_threshold() == D(10)
    monkeypatch.setenv("FINANCE_PORTFOLIO_SUSPECT_PCT", "nonsense")
    assert PSY.suspect_threshold() == D(40)
    monkeypatch.delenv("FINANCE_PORTFOLIO_SUSPECT_PCT")
    assert PSY.suspect_threshold() == D(40)


# ── manual quotes and isolation ──────────────────────────────────────────────

def test_a_manual_quote_wins_per_person_and_a_manual_instrument_is_never_requested(be):
    async def go():
        await world(be)
        await world(be, person=DAVE, acct="acc-d", inst_id="ins-d")
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 100)], adjusted=False)
        sync = PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 14))
        await sync.run(CAROL, date(2026, 3, 14))
        await be.store.put_prices([StoredPrice(PricePoint(L, date(2026, 3, 6), D(777), "EUR", False, "manual", PriceKind.MANUAL), utc(2026, 3, 14), person=CAROL)])
        carol = await PSY.load_book(be.store, CAROL)
        dave = await PSY.load_book(be.store, DAVE)
        # a manual instrument: provider never called
        man = Instrument("ins-m", CAROL, "EUR", kind="manual", name="Painting share", quote_mode="manual")
        man = replace(man, listing=listing_key(man))
        await be.store.save_instrument(man)
        await be.store.add_activities(CAROL, "acc-1", [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(
            [act("acc-1", date(2026, 3, 5), ActivityType.BUY, "ins-m", "1", "300", "300")])])
        plan = await sync.plan(CAROL, date(2026, 3, 14))
        return carol, dave, plan, p
    carol, dave, plan, p = run(go())
    assert carol.prices.on("ins-a", date(2026, 3, 6)).close == D(777) and carol.prices.on("ins-a", date(2026, 3, 6)).kind == PriceKind.MANUAL
    assert dave.prices.on("ins-d", date(2026, 3, 6)).close == D(100)                  # the shared provider close, never her 777
    assert all("inst:ins-m" != pl.key for pl in plan)


def test_another_persons_manual_quote_does_not_change_my_valuation_of_the_same_listing(be):
    async def go():
        await world(be)
        await world(be, person=DAVE, acct="acc-d", inst_id="ins-d")                       # the same listing, his own instrument id
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 100)], adjusted=False)
        await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))
        await be.store.put_prices([StoredPrice(PricePoint(L, date(2026, 3, 11), D(1), "EUR", False, "manual", PriceKind.MANUAL), utc(2026, 3, 14), person=CAROL)])
        for person, acct in ((CAROL, "acc-1"), (DAVE, "acc-d")):
            await RC.recompute_account(be.store, person, acct, date(2026, 3, 13))
        return ({s.day: s.positions_value for s in await be.store.snapshots(CAROL, "acc-1")},
                {s.day: s.positions_value for s in await be.store.snapshots(DAVE, "acc-d")})
    carol, dave = run(go())
    assert carol[date(2026, 3, 11)] == D(10) and carol[date(2026, 3, 12)] == D(1000)       # her manual 1.00 on the 11th, nothing else
    assert dave[date(2026, 3, 11)] == D(1000)


# ── coverage and the call budget ─────────────────────────────────────────────

def test_a_range_obtained_is_not_asked_again_and_the_incremental_asks_only_the_new_days(be):
    async def go():
        await world(be)
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 100), days(date(2026, 3, 14), date(2026, 3, 17), 101)], adjusted=False)
        sync = lambda d: PSY.PriceSync(be.store, reg(p), clock=lambda: utc(d.year, d.month, d.day))
        r1 = await sync(date(2026, 3, 14)).run(CAROL, date(2026, 3, 14))
        again = await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 14)).plan(CAROL, date(2026, 3, 14))
        r2 = await sync(date(2026, 3, 18)).run(CAROL, date(2026, 3, 18))
        return r1, again, r2, p.asked, await be.store.coverage(L)
    r1, again, r2, asked, cov = run(go())
    assert r1.requests == 1 and r2.requests == 1
    assert asked[0][1] == date(2026, 2, 23)                                          # a week before the first activity
    assert asked[1][1] == date(2026, 3, 14) and len(asked) == 2                       # only from the day after the last covered one
    assert [(c.from_day, c.to_day, c.status) for c in cov] == [(date(2026, 2, 23), date(2026, 3, 13), "ok"), (date(2026, 3, 14), date(2026, 3, 17), "ok")]
    assert [pl.start for pl in again] == [date(2026, 3, 14)]                          # today is never «covered»: one daily request


def test_no_data_is_a_coverage_row_too_so_a_delisted_instrument_is_not_asked_every_day(be):
    async def go():
        await world(be)
        p = Scripted(script=[{}])
        r1 = await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))
        plan = await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 14)).plan(CAROL, date(2026, 3, 14))
        return r1, plan, await be.store.coverage(L)
    r1, plan, cov = run(go())
    assert [o.status for o in r1.outcomes] == ["no_data"] and cov[0].status == "no_data"
    assert [pl.start for pl in plan] == [date(2026, 3, 14)]


def test_a_cap_a_failure_or_a_stale_answer_never_marks_a_listing_as_covered(be, monkeypatch):
    async def go():
        await world(be)
        outs = []
        # failure
        bad = Scripted(script=[RuntimeError("boom")])
        outs.append((await PSY.PriceSync(be.store, reg(bad), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))).outcomes[0])
        # cap reached
        monkeypatch.setenv("FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY", "0")
        capped = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 100)])
        outs.append((await PSY.PriceSync(be.store, reg(capped), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))).outcomes[0])
        monkeypatch.delenv("FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY")
        # stale cache answer
        stale = Scripted(script=[R.PriceBatch([R.PricePoint(L, date(2026, 3, 10), D(100), "EUR", False, "fake")], stale=True)])
        outs.append((await PSY.PriceSync(be.store, reg(stale), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))).outcomes[0])
        return outs, await be.store.coverage(L), capped.asked
    outs, cov, capped_asked = run(go())
    assert [o.status for o in outs] == ["failed", "deferred", "stale"] and cov == [] and capped_asked == []
    assert outs[2].points == 1 and run(be.store.prices(L, date(2026, 1, 1), date(2026, 12, 31))) == []   # a stale answer is reported, never stored


def test_the_backfill_respects_the_daily_cap_across_listings_and_resumes_the_next_day(be, monkeypatch):
    monkeypatch.setenv("FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY", "2")
    clock = Clock()

    async def go():
        await be.account(CAROL, "acc-1")
        for i in range(5):
            inst = Instrument(f"ins-{i}", CAROL, "EUR", ticker=f"ZZ{chr(65 + i)}{chr(65 + i)}", exchange_mic="XETR")
            await be.store.save_instrument(replace(inst, listing=listing_key(inst)))
        rows = [act("acc-1", date(2026, 3, 2), ActivityType.BUY, f"ins-{i}", "1", "10", "10") for i in range(5)]
        await be.store.add_activities(CAROL, "acc-1", [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(rows)])
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 10)], adjusted=False)
        ledger = MemoryMarketLedger()
        sync = PSY.PriceSync(be.store, reg(p, ledger=ledger, clock=clock), clock=lambda: utc(2026, 3, 14))
        r1 = await sync.run(CAROL, date(2026, 3, 14))
        wire1 = core.http().requests_by.get("fake", 0)
        covered1 = [k for k in [f"ZZ{chr(65 + i)}{chr(65 + i)}@XETR" for i in range(5)] if await be.store.coverage(k)]
        clock.t += 86400                                                                # the next day the cap is fresh
        r2 = await PSY.PriceSync(be.store, reg(p, ledger=ledger, clock=clock), clock=lambda: utc(2026, 3, 15)).run(CAROL, date(2026, 3, 15))
        return r1, wire1, covered1, r2, core.http().requests_by.get("fake", 0)
    r1, wire1, covered1, r2, wire2 = run(go())
    assert wire1 == 2 and [o.status for o in r1.outcomes].count("ok") == 2 and [o.status for o in r1.outcomes].count("deferred") == 3
    assert len(covered1) == 2                                                          # the three capped ones carry no coverage row
    assert wire2 == 4 and [o.status for o in r2.outcomes].count("ok") == 2             # day 2: two more, the others (and the incremental) wait


def test_a_run_limit_stops_the_requests(be):
    async def go():
        await world(be)
        await world(be, acct="acc-2", ticker="ZZBB", inst_id="ins-b")
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 10)], adjusted=False)
        return await PSY.PriceSync(be.store, reg(p), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14), max_requests=1)
    r = run(go())
    assert r.requests == 1 and sorted(o.status for o in r.outcomes) == ["deferred", "ok"]


def test_a_dry_run_plans_and_calls_nothing_and_touches_no_ledger(be):
    async def go():
        await world(be)
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 10)])
        ledger = MemoryMarketLedger()
        r = await PSY.PriceSync(be.store, reg(p, ledger=ledger), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14), dry_run=True)
        return r, p.asked, sum(ledger.count("fake", d) for d in ("2026-03-14", "2026-12-15", "2027-01-15")), await be.store.coverage(L), core.http().requests_made
    r, asked, used, cov, wire = run(go())
    assert r.dry_run and [(pl.key, pl.kind, pl.providers) for pl in r.planned] == [(L, "price", ("fake",))]
    assert asked == [] and used == 0 and cov == [] and wire == 0 and r.outcomes == []


def test_an_unreadable_ledger_aborts_before_any_request(be):
    async def go():
        await world(be)
        db = LedgerDb()
        led = PgMarketLedger("dsn", connect=db.connect)
        db.fail = True
        p = Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 10)])
        r = await PSY.PriceSync(be.store, reg(p, ledger=led), clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))
        return r, p.asked
    r, asked = run(go())
    assert r.aborted == "ledger_unavailable" and asked == [] and r.outcomes == []


def test_a_registry_without_a_ledger_is_refused():
    with pytest.raises(ValueError):
        PSY.build_pricing_registry(None)


# ── fail-over and the wire (mocked HTTP) ─────────────────────────────────────

def chart(closes, ccy="EUR"):
    ts = [int(datetime(d.year, d.month, d.day, 15, tzinfo=timezone.utc).timestamp()) for d in closes]
    cl = [float(c) for c in closes.values()]
    return json.dumps({"chart": {"result": [{"meta": {"currency": ccy, "symbol": "ZZAA.DE", "regularMarketTime": ts[-1], "regularMarketPrice": cl[-1]},
                                             "timestamp": ts, "indicators": {"quote": [{"close": cl}], "adjclose": [{"adjclose": cl}]}}], "error": None}})


def test_a_failing_yahoo_fails_over_through_the_registry_to_the_next_provider_with_mocked_http(be, _net):
    async def go():
        await world(be)
        _net.reply(lambda r: httpx.Response(503, text="down"))
        second = Scripted("second", script=[days(date(2026, 3, 2), date(2026, 3, 13), 100)], adjusted=False, prio=50)
        r = reg(builtin.YahooProvider(), second, ledger=MemoryMarketLedger())
        return await PSY.PriceSync(be.store, r, clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14)), second.asked, await be.store.prices(L, date(2026, 3, 1), date(2026, 3, 31))
    rep, asked, rows = run(go())
    assert rep.outcomes[0].status == "ok" and rep.outcomes[0].provider == "second" and len(asked) == 1
    assert {p.point.source for p in rows} == {"second"} and len(rows) == 10
    assert _net.requests and all(r.url.host.endswith("finance.yahoo.com") for r in _net.requests)      # Yahoo WAS tried, over the mocked wire


def test_yahoo_closes_come_back_flagged_adjusted_and_the_row_keeps_its_fetch_time(be, _net):
    async def go():
        await world(be)
        _net.reply(ok(chart(days(date(2026, 3, 2), date(2026, 3, 13), 100))))
        r = reg(builtin.YahooProvider(), ledger=MemoryMarketLedger())
        rep = await PSY.PriceSync(be.store, r, clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))
        return rep, await be.store.prices(L, date(2026, 3, 1), date(2026, 3, 31))
    rep, rows = run(go())
    assert rep.outcomes[0].status == "ok" and all(p.point.adjusted and p.fetched_at == utc(2026, 3, 14) for p in rows)


# ── the ECB for FX ───────────────────────────────────────────────────────────

def ecb_csv(rows):
    return "KEY,FREQ,CURRENCY,TIME_PERIOD,OBS_VALUE\n" + "\n".join(f"EXR.D.X.EUR.SP00.A,D,X,{d},{v}" for d, v in rows)


def test_fx_prefers_the_ecb_then_yahoo_and_the_pair_is_exact_decimal(be, _net, monkeypatch):
    async def go():
        await world(be, extra=[act("acc-1", date(2026, 3, 3), ActivityType.DEPOSIT, amount="100", currency="USD")])
        usd = ecb_csv([("2026-03-03", "1.1000"), ("2026-03-04", "1.2500"), ("2026-03-05", "1.0")])
        _net.reply(lambda r: ok(usd))
        registry = PSY.build_pricing_registry(MemoryMarketLedger(), extra=[Scripted(script=[days(date(2026, 3, 2), date(2026, 3, 13), 10)], adjusted=False)])
        sync = PSY.PriceSync(be.store, registry, clock=lambda: utc(2026, 3, 14))
        plan = await sync.plan(CAROL, date(2026, 3, 14))
        rep = await sync.run(CAROL, date(2026, 3, 14))
        return plan, rep, await be.store.fx("EUR", "USD", date(2026, 2, 1), date(2026, 3, 31)), _net.requests
    plan, rep, fx, reqs = run(go())
    fxplan = next(p for p in plan if p.kind == "fx")
    assert fxplan.key == "fx:EURUSD" and fxplan.providers[:2] == ("ecb", "yahoo")
    assert next(o for o in rep.outcomes if o.key == "fx:EURUSD").provider == "ecb"
    assert [(f.point.day.day, f.point.rate, f.point.source) for f in fx] == [(3, D("1.1"), "ecb"), (4, D("1.25"), "ecb"), (5, D("1"), "ecb")]
    assert any("data-api.ecb.europa.eu" in str(r.url) and "EXR/D.USD.EUR.SP00.A" in str(r.url) for r in reqs)


def test_the_ecb_crosses_two_currencies_through_the_euro_and_inverts_for_a_euro_quote(_net):
    async def go():
        csvs = {"USD": ecb_csv([("2026-03-03", "1.25")]), "GBP": ecb_csv([("2026-03-03", "0.8")])}

        def route(r):
            ccy = str(r.url.path).split("/D.")[1].split(".")[0]
            return ok(csvs[ccy])
        _net.reply(route)
        prov = PSY.ECBProvider()
        mk = lambda s: R.Listing(key="fx", symbol=s, kind=R.FX)
        usd_eur = await prov.quote_range(mk("USD/EUR"), date(2026, 3, 1), date(2026, 3, 31))
        gbp_usd = await prov.quote_range(mk("GBP/USD"), date(2026, 3, 1), date(2026, 3, 31))
        eur_usd = await prov.quote_latest(mk("EUR/USD"))
        return usd_eur, gbp_usd, eur_usd
    usd_eur, gbp_usd, eur_usd = run(go())
    assert usd_eur[0].close == D("0.8") and usd_eur[0].currency == "EUR"            # 1 USD = 1/1.25 EUR, exact (no float noise)
    assert gbp_usd[0].close == D("1.5625")                                           # 1 GBP = 1.25/0.8 USD
    assert eur_usd[0].close == D("1.25")


def test_a_currency_the_ecb_does_not_publish_falls_back_without_a_penalty(_net):
    async def go():
        _net.reply(httpx.Response(404, text="no series"))
        yahoo_like = Scripted("second", kinds=(R.FX,), script=[{date(2026, 3, 3): "7.5"}], adjusted=False, prio=20)
        r = reg(PSY.ECBProvider(), yahoo_like, ledger=MemoryMarketLedger(), settings=R.MarketSettings(preferred_kind={"fx": "ecb"}))
        res = await r.fx_range("EUR", "XYZ", date(2026, 3, 1), date(2026, 3, 31))
        return res, r.breaker_state("ecb")
    res, breaker = run(go())
    assert res.provider == "second" and res.points[0].rate == D("7.5") and [a.outcome for a in res.attempts] == ["empty", "ok"] and breaker == "closed"


def test_the_pricing_registry_opens_only_the_hosts_of_what_is_configured_and_prefers_the_ecb_for_fx(monkeypatch):
    monkeypatch.delenv("FINANCE_PRICE_ALPHAVANTAGE_KEY_FILE", raising=False)
    r = PSY.build_pricing_registry(MemoryMarketLedger())
    assert "ecb" in r.providers and r.settings.preferred_kind["fx"] == "ecb"
    assert r.plan(R.Listing(key="fx", symbol="EUR/USD", kind=R.FX), historical=True)[0] == "ecb"
    installer = PSY.build_pricing_registry(MemoryMarketLedger(), R.MarketSettings(preferred_kind={"fx": "yahoo"}))
    assert installer.plan(R.Listing(key="fx", symbol="EUR/USD", kind=R.FX), historical=True)[0] == "yahoo"


# ── privacy on the wire ──────────────────────────────────────────────────────

def test_no_request_carries_an_amount_a_quantity_a_person_or_an_account_name(be, _net):
    async def go():
        await be.account(CAROL, "acc-secret-777", base_currency="EUR")
        inst = Instrument("ins-a", CAROL, "EUR", name="Carol's retirement fund", ticker="ZZAA", exchange_mic="XETR")
        await be.store.save_instrument(replace(inst, listing=listing_key(inst)))
        rows = [act("acc-secret-777", date(2026, 3, 2), ActivityType.BUY, "ins-a", "123456.789", "4321.5", "533333333.1", note="SECRET NOTE", currency="USD")]
        await be.store.add_activities(CAROL, "acc-secret-777", [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(rows)])
        _net.reply(lambda r: ok(chart(days(date(2026, 3, 2), date(2026, 3, 13), 100)) if "yahoo" in str(r.url) else ecb_csv([("2026-03-03", "1.1")])))
        registry = PSY.build_pricing_registry(MemoryMarketLedger())
        rep = await PSY.PriceSync(be.store, registry, clock=lambda: utc(2026, 3, 14)).run(CAROL, date(2026, 3, 14))
        return rep
    rep = run(go())
    wire = json.dumps([(m, u, p, j) for m, u, p, j in core.http().sent], default=str) + repr(rep)
    assert core.http().sent and "ZZAA" in wire
    for secret in ("123456", "4321.5", "533333333", "SECRET NOTE", "acc-secret", "carol", "Carol", "retirement"):
        assert secret not in wire, secret


def test_the_breaker_state_lives_in_the_pg_ledger_so_a_new_registry_sees_it_open(be, _net):
    async def go():
        db = LedgerDb()
        led = PgMarketLedger("dsn", connect=db.connect)
        bad = Scripted(script=[RuntimeError("boom")])
        clock = Clock()
        lst = R.Listing(key="L", symbol="ZZAA", kind=R.EQUITY, mic="XETR")
        first = reg(bad, ledger=led, clock=clock)
        for _ in range(3):
            await first.range(lst, date(2026, 12, 1), date(2026, 12, 15))
        fresh = reg(Scripted(script=[{date(2026, 12, 10): 5}]), ledger=led, clock=clock)         # a restart: only the ledger remembers
        res = await fresh.range(lst, date(2026, 12, 1), date(2026, 12, 15))
        return bad.asked, res, fresh.breaker_state("fake")
    asked, res, state = run(go())
    assert len(asked) == 3 and res.status == "missing" and [a.outcome for a in res.attempts] == ["breaker_open"] and state == "open"
