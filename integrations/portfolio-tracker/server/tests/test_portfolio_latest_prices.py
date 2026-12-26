# SPDX-License-Identifier: MPL-2.0
"""SPEC 942.5, latest-price accumulation: the Boerse Frankfurt LATEST endpoint family as a registry provider, the price sync that
stores each day's latest as that day's derived close, the per-instrument unit (`quote_scale`), and the one-time CSV quote import.
Everything runs on invented ISINs, invented prices and a mocked transport: the real host is never called."""
import json
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Decimal

import httpx
import pytest
from market_p2 import Net, hosts_reset, install, ok, run as arun  # noqa: F401
from portfolio_store_support import D, make_backend, run
from test_portfolio_store_pricesync import Clock, act, reg

from finance_agent.market import core
from finance_agent.market import registry as R
from finance_agent.market.budget import MemoryMarketLedger
from finance_agent.market.providers import boerse_frankfurt as BF
from finance_agent.native.portfolio import instruments as INS
from finance_agent.native.portfolio import pricesync as PSY
from finance_agent.native.portfolio import quotes as QT
from finance_agent.native.portfolio import recompute as RC
from finance_agent.native.portfolio.store import Instrument, StoredPrice, listing_key
from finance_agent.native.portfolio.types import ActivityType, PriceKind, PricePoint, with_fingerprints

LATEST = "https://latest.example.net/v1/price?isin={isin}&mic={mic}"           # an invented installer endpoint
BOND, FUND = "ZZ000TEST016", "ZZ000TEST024"                                      # invented; the second must pass the check digit too
CAROL, DAVE = "carol", "dave"
TODAY = date(2026, 12, 15)


def answer(price="86.125", stamp="2026-12-15T17:27:01+01:00", ccy="EUR", percent=True):
    return json.dumps({"lastPrice": float(Decimal(price)) if price is not None else None, "timestampLastPrice": stamp,
                       "currency": {"originalValue": ccy}, "tradedInPercent": percent, "dayHigh": 87, "dayLow": 85,
                       "closingPricePrevTradingDay": 86})


def utc(y, m, d, h=19):
    return datetime(y, m, d, h, tzinfo=timezone.utc)


@pytest.fixture
def bf(monkeypatch):
    monkeypatch.setenv(BF.LATEST_URL_ENV, LATEST)
    monkeypatch.delenv(BF.URL_ENV, raising=False)
    monkeypatch.setitem(core.LIMITS, "boerse_frankfurt", core.Limits(0.0, 5.0, 0))
    p = BF.BoerseFrankfurt()
    p.open_hosts()
    return p


def lst(isin=BOND, mic="", kind=R.BOND):
    return R.Listing("isin:" + isin, isin, kind, mic, isin=isin, currency="EUR")


# ── the provider ─────────────────────────────────────────────────────────────

def test_off_by_default_and_the_template_is_validated(monkeypatch):
    monkeypatch.delenv(BF.LATEST_URL_ENV, raising=False)
    monkeypatch.delenv(BF.URL_ENV, raising=False)
    p = BF.BoerseFrankfurt()
    assert not p.configured() and R.Registry([p]).plan(lst(), historical=False) == []
    for bad in ("http://x.example.net/{isin}", "https://x.example.net/{isin}/{from}", "https://x.example.net/{isin}/{secret}",
                "https://u:p@x.example.net/{isin}", "https://x.example.net:8443/{isin}", "https://10.1.2.3/{isin}",
                "https://{isin}.example.net/x", "nonsense"):
        monkeypatch.setenv(BF.LATEST_URL_ENV, bad)
        assert not BF.BoerseFrankfurt().configured(), bad
    monkeypatch.setenv(BF.LATEST_URL_ENV, LATEST)
    p = BF.BoerseFrankfurt()
    assert p.configured() and p.capabilities.latest and not p.capabilities.historical and p.accumulate_latest


def test_the_host_joins_the_allow_list_only_when_configured_and_an_unopened_host_is_unreachable(monkeypatch):
    monkeypatch.setenv(BF.LATEST_URL_ENV, LATEST)
    assert not core.host_allowed("latest.example.net")
    p = BF.BoerseFrankfurt()
    install(Net().reply(ok(answer())))
    with pytest.raises(core.MarketError):
        arun(p.quote_latest(lst()))                                              # never opened: refused before the wire
    p.open_hosts()
    assert core.host_allowed("latest.example.net")


def test_a_bond_price_stays_in_percent_and_is_dated_by_the_exchange_local_day(bf):
    net = Net().reply(ok(answer("86.125", "2026-12-15T17:27:01+01:00")))
    install(net)
    (pt,) = arun(bf.quote_latest(lst()))
    assert (pt.day, pt.close, pt.currency, pt.source, pt.kind, pt.adjusted) == (
        date(2026, 12, 15), Decimal("86.125"), "EUR", "boerse_frankfurt_latest", "derived", False)       # raw: the scale is the sync's
    u = net.requests[0].url
    assert u.host == "latest.example.net" and dict(u.params) == {"isin": BOND, "mic": "XFRA"}             # the default venue
    # an intraday stamp late in UTC is already the next day in Frankfurt; a naive stamp is taken as local
    for stamp, day in (("2026-12-15T23:30:00+00:00", date(2026, 12, 16)), ("2026-12-15T23:30:00Z", date(2026, 12, 16)),
                       ("2026-12-15T00:10:00+01:00", date(2026, 12, 15)), ("2026-12-14T22:59:00+00:00", date(2026, 12, 14)),
                       ("2026-12-14T09:00:00", date(2026, 12, 14))):
        assert BF.exchange_day(stamp) == day, stamp


def test_the_listings_own_venue_is_sent_and_a_foreign_one_is_not_served(bf):
    net = Net().reply(ok(answer()))
    install(net)
    arun(bf.quote_latest(lst(mic="XETR")))
    assert dict(net.requests[0].url.params)["mic"] == "XETR"
    with pytest.raises(R.NextProvider):
        arun(bf.quote_latest(lst(mic="XPAR")))
    with pytest.raises(R.NextProvider):
        arun(bf.quote_latest(R.Listing("x", "ZZ", R.BOND, "", isin="ZZ000TEST011")))     # bad check digit: nothing leaves


@pytest.mark.parametrize("body", ["<html>blocked</html>", "{}", "[]", answer(price=None), answer("0"), answer("-3"),
                                  answer(stamp="not a date"), answer(stamp="2999-01-01T10:00:00+01:00"), answer(ccy="EURO"),
                                  json.dumps({"lastPrice": "NaN", "timestampLastPrice": "2026-12-15T10:00:00+01:00",
                                              "currency": {"originalValue": "EUR"}})])
def test_a_malformed_answer_is_a_penalty_never_a_guess(bf, body):
    install(Net().reply(ok(body)))
    with pytest.raises(R.FailoverPenalty):
        arun(bf.quote_latest(lst()))


def test_a_refusal_parks_the_adapter_and_no_more_requests_go_out(bf):
    net = Net().reply(httpx.Response(403, text=""))
    install(net)
    r = R.Registry([bf], ledger=MemoryMarketLedger(), clock=Clock(), resolver=R.SymbolResolver({"mics": {}}))
    res = arun(r.latest(lst()))
    assert [a.outcome for a in res.attempts] == ["auth"] and res.points == []
    assert r.breaker_state("boerse_frankfurt") == "open"
    n = len(net.requests)
    res = arun(r.latest(lst()))
    assert [a.outcome for a in res.attempts] == ["breaker_open"] and len(net.requests) == n


def test_three_malformed_answers_in_a_row_open_the_breaker(bf):
    install(Net().reply(ok("<html>no</html>")))
    r = R.Registry([bf], ledger=MemoryMarketLedger(), clock=Clock(), resolver=R.SymbolResolver({"mics": {}}))
    for _ in range(3):
        assert [a.outcome for a in arun(r.latest(lst())).attempts] == ["failed"]
    assert r.breaker_state("boerse_frankfurt") == "open"


def test_the_cap_defaults_to_fifty_a_day_and_the_history_mode_is_unchanged(bf, monkeypatch):
    from finance_agent.market.budget import daily_cap
    assert daily_cap("boerse_frankfurt") == 50
    monkeypatch.setenv(BF.URL_ENV, "https://prices.example.net/h/{isin}?mic={mic}&from={from}&to={to}")
    both = BF.BoerseFrankfurt()
    assert both.capabilities.historical and both.capabilities.latest
    net = Net().reply(ok(json.dumps({"data": [{"date": "2026-12-09", "close": 50.5}]})))
    install(net)
    both.open_hosts()
    (pt,) = arun(both.quote_range(lst(mic="XETR", kind=R.ETF), date(2026, 12, 1), date(2026, 12, 31)))
    assert (pt.kind, pt.source) == ("provider", "boerse_frankfurt")                  # the history path still says «provider»


# ── the sync: one derived row a day ──────────────────────────────────────────

@pytest.fixture(params=["memory", "pg"])
def be(request, monkeypatch):
    return make_backend(request.param, monkeypatch)


async def holding(be, person, isin, kind="bond", qty="1000", price="0.99", scale=None, inst_id=None, acct=None, mode="provider", day=date(2026, 12, 1)):
    acct = acct or "acc-" + person
    await be.account(person, acct)
    i = Instrument(inst_id or "ins-" + isin[-4:], person, "EUR", kind=kind, isin=isin, quote_mode=mode,
                   quote_scale=Decimal(scale) if scale else Decimal(1))
    i = replace(i, listing=listing_key(i))
    await be.store.save_instrument(i)
    await be.store.add_alias(person, i.id, "isin", isin)
    rows = [act(acct, day, ActivityType.DEPOSIT, amount="5000"),
            act(acct, day, ActivityType.BUY, i.id, qty, price, str(Decimal(qty) * Decimal(price)))]
    await be.store.add_activities(person, acct, [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(rows)])
    return i, acct


def latest_outcomes(rep):
    """The range backfill may say `no_provider` for a bond nobody serves with history: that is not what these tests look at."""
    return [o.status for o in rep.outcomes if o.status != "no_provider"]


def sync(be, bf, net_body, day=TODAY, hour=19):
    net = Net().reply(net_body if not isinstance(net_body, str) else ok(net_body))
    install(net)
    r = R.Registry([bf], ledger=MemoryMarketLedger(), clock=Clock(), resolver=R.SymbolResolver({"mics": {}}))
    s = PSY.PriceSync(be.store, r, clock=lambda: utc(day.year, day.month, day.day, hour))
    return s, net


def test_bond_percent_becomes_a_fraction_and_a_fund_stays_raw(be, bf):
    async def go():
        bond, ab = await holding(be, CAROL, BOND, scale="0.01")
        fund, af = await holding(be, DAVE, FUND, kind="fund", qty="10", price="11.4", scale=None)
        out = {}
        for person, inst, body in ((CAROL, bond, answer("86.125")), (DAVE, fund, answer("11.47", percent=False))):
            s, net = sync(be, bf, body)
            rep = await s.run(person, TODAY)
            out[person] = (rep.count("ok"), rep.requests, await be.store.prices(inst.listing, TODAY, TODAY, person), await PSY.load_book(be.store, person, [inst]))
        return bond, fund, out
    bond, fund, out = run(go())
    n, req, rows, book = out[CAROL]
    assert (n, req) == (1, 1) and [(r.point.close, r.point.kind, r.point.source) for r in rows] == [(D("86.125"), PriceKind.DERIVED, "boerse_frankfurt_latest")]
    assert book.prices.on(bond.id, TODAY).close == D("0.86125") and book.prices.on(bond.id, TODAY).kind == PriceKind.DERIVED   # x0.01 at read time
    n, req, rows, book = out[DAVE]
    assert rows[0].point.close == D("11.47") and book.prices.on(fund.id, TODAY).close == D("11.47")


def test_a_run_twice_the_same_day_is_one_row_and_the_next_day_adds_one(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND, scale="0.01")
        s, _ = sync(be, bf, answer("86.125"))
        await s.run(CAROL, TODAY)
        s, _ = sync(be, bf, answer("86.5"))                                     # a later poll of the same day: the same row, refreshed
        await s.run(CAROL, TODAY)
        same_day = await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, CAROL)
        s, _ = sync(be, bf, answer("86.75", "2026-12-16T10:00:00+01:00"), day=date(2026, 12, 16), hour=10)
        await s.run(CAROL, date(2026, 12, 16))
        return same_day, await be.store.prices(bond.listing, date(2026, 12, 1), date(2026, 12, 31), CAROL)
    same_day, after = run(go())
    assert [(r.point.day, r.point.close) for r in same_day] == [(TODAY, D("86.5"))]
    assert [(r.point.day, r.point.close) for r in after] == [(TODAY, D("86.5")), (date(2026, 12, 16), D("86.75"))]


def test_a_manual_quote_for_today_is_never_overwritten_and_needs_no_request(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND, scale="0.01")
        await be.store.put_prices([StoredPrice(PricePoint(bond.listing, TODAY, D("0.8"), "EUR", False, "manual", PriceKind.MANUAL),
                                               utc(2026, 12, 15), person=CAROL)])
        s, net = sync(be, bf, answer("86.125"))
        rep = await s.run(CAROL, TODAY)
        return rep, net, await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, CAROL)
    rep, net, rows = run(go())
    assert rep.requests == 0 and net.requests == [] and latest_outcomes(rep) == []
    assert [(r.point.close, r.point.kind) for r in rows] == [(D("0.8"), PriceKind.MANUAL)]


def test_a_csv_backfill_up_to_yesterday_then_the_latest_starts_today_and_touches_nothing_before(be, bf):
    """The documented order: backfill with the CSV, then switch the accumulation on. Yesterday's manual row must not block it."""
    async def go():
        bond, _ = await holding(be, CAROL, BOND, scale="0.01")
        csv = f"date,isin_or_symbol,price,currency\n2026-12-11,{BOND},0.9931,EUR\n2026-12-14,{BOND},0.9912,EUR\n"
        await QT.commit_quotes(be.store, CAROL, await QT.plan_quotes(be.store, CAROL, csv.encode(), today=TODAY))
        s, net = sync(be, bf, answer("86.125"))
        rep = await s.run(CAROL, TODAY)
        return rep, net, await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, CAROL)
    rep, net, rows = run(go())
    assert len(net.requests) == 1 and latest_outcomes(rep) == ["ok"]
    assert [(r.point.day.day, r.point.close, r.point.kind.value) for r in rows] == [
        (11, D("0.9931"), "manual"), (14, D("0.9912"), "manual"), (15, D("86.125"), "derived")]


def test_a_provider_close_in_the_look_back_means_a_real_source_feeds_it(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND, scale="0.01")
        await be.store.put_prices([StoredPrice(PricePoint(bond.listing, date(2026, 12, 14), D("0.99"), "EUR", False, "yahoo", PriceKind.PROVIDER), utc(2026, 12, 14))])
        s, net = sync(be, bf, answer())
        return await s.run(CAROL, TODAY), net
    rep, net = run(go())
    assert net.requests == [] and latest_outcomes(rep) == []


def test_the_write_is_refused_over_a_manual_or_official_close_of_the_stamped_day(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND, scale="0.01")
        old = date(2026, 11, 20)                                                # outside the look-back, so a request is planned
        await be.store.put_prices([StoredPrice(PricePoint(bond.listing, old, D("0.7"), "EUR", False, "manual", PriceKind.MANUAL), utc(2026, 11, 20), person=CAROL)])
        s, net = sync(be, bf, answer("70", "2026-11-20T17:00:00+01:00"))
        rep = await s.run(CAROL, TODAY)
        official = date(2026, 11, 19)
        await be.store.put_prices([StoredPrice(PricePoint(bond.listing, official, D("0.69"), "EUR", False, "yahoo", PriceKind.PROVIDER), utc(2026, 11, 19))])
        s, net2 = sync(be, bf, answer("69", "2026-11-19T17:00:00+01:00"))
        rep2 = await s.run(CAROL, TODAY)
        return bond, rep, net, rep2, await be.store.prices(bond.listing, official, TODAY, CAROL)
    bond, rep, net, rep2, rows = run(go())
    assert len(net.requests) == 1 and latest_outcomes(rep) == ["skipped"] and latest_outcomes(rep2) == ["skipped"]
    assert sorted((r.point.day.isoformat(), str(r.point.close), r.point.kind.value) for r in rows) == [
        ("2026-11-19", "0.69000000", "provider"), ("2026-11-20", "0.70000000", "manual")]


def test_what_is_never_polled(be, bf):
    async def go():
        sold, _ = await holding(be, CAROL, BOND)
        await be.store.add_activities(CAROL, "acc-" + CAROL, [replace(a, id="act-" + a.fingerprint[:24]) for a in with_fingerprints(
            [act("acc-" + CAROL, date(2026, 12, 5), ActivityType.SELL, sold.id, "1000", "0.99", "990")])])
        man, _ = await holding(be, DAVE, FUND, kind="manual", mode="manual")
        s, net = sync(be, bf, answer())
        a = await s.run(CAROL, TODAY)
        b = await s.run(DAVE, TODAY)
        return net, a, b
    net, a, b = run(go())
    assert net.requests == [] and latest_outcomes(a) == [] and latest_outcomes(b) == []


def test_without_the_latest_url_nothing_is_planned_and_a_dry_run_calls_nothing(be, monkeypatch, bf):
    async def go():
        await holding(be, CAROL, BOND)
        s, net = sync(be, bf, answer())
        dry = await s.run(CAROL, TODAY, dry_run=True)
        monkeypatch.delenv(BF.LATEST_URL_ENV)
        off = await s.run(CAROL, TODAY)
        return net, dry, off
    net, dry, off = run(go())
    assert [(p.kind, p.providers) for p in dry.planned if p.kind == "latest"] == [("latest", ("boerse_frankfurt",))]
    assert net.requests == [] and latest_outcomes(off) == [] and off.requests == 0


def test_a_refused_endpoint_stores_nothing_and_reports_it(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND)
        s, net = sync(be, bf, httpx.Response(403, text=""))
        rep = await s.run(CAROL, TODAY)
        return bond, rep, await be.store.prices(bond.listing, TODAY, TODAY, CAROL)
    bond, rep, rows = run(go())
    assert latest_outcomes(rep) == ["failed"] and rows == []


def test_privacy_only_the_isin_and_the_venue_leave(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND, qty="123456", price="0.97")
        s, net = sync(be, bf, answer())
        await s.run(CAROL, TODAY)
        return net
    net = run(go())
    r = net.requests[0]
    assert r.method == "GET" and not r.content and dict(r.url.params) == {"isin": BOND, "mic": "XFRA"}
    seen = f"{r.url} {dict(r.headers)}".lower()
    for private in (CAROL, "123456", "0.97", "acc-", "ins-", "5000"):
        assert private not in seen


# ── the unit is a per-instrument setting, applied at read time ────────────────

def test_the_unit_can_be_changed_later_without_touching_a_stored_price(be, bf):
    async def go():
        bond, _ = await holding(be, CAROL, BOND)                                 # created with the default: as quoted
        s, _ = sync(be, bf, answer("86.125"))
        await s.run(CAROL, TODAY)
        raw = (await PSY.load_book(be.store, CAROL, [bond])).prices.on(bond.id, TODAY).close
        await INS.set_quote_scale(be.store, CAROL, bond.id, INS.parse_scale("percent"))
        again = await be.store.instrument(CAROL, bond.id)
        scaled = (await PSY.load_book(be.store, CAROL, [again])).prices.on(bond.id, TODAY).close
        stored = (await be.store.prices(bond.listing, TODAY, TODAY, CAROL))[0].point.close
        dirty = (await be.store.account(CAROL, "acc-" + CAROL)).dirty_from
        return raw, scaled, stored, again.quote_scale, dirty
    raw, scaled, stored, scale, dirty = run(go())
    assert (raw, scaled, stored, scale) == (D("86.125"), D("0.86125"), D("86.125"), D("0.01")) and dirty is not None


def test_scale_words_and_refusals():
    assert INS.parse_scale("percent") == D("0.01") and INS.parse_scale("raw") == 1 and INS.parse_scale("0.5") == D("0.5")
    for bad in ("0", "-1", "abc", "NaN", "1001"):
        with pytest.raises(Exception):
            INS.parse_scale(bad)


def test_only_latest_rows_are_scaled_a_manual_or_provider_row_never(be):
    async def go():
        bond, _ = await holding(be, CAROL, BOND, scale="0.01")
        await be.store.put_prices([
            StoredPrice(PricePoint(bond.listing, date(2026, 12, 2), D("0.98"), "EUR", False, "yahoo", PriceKind.PROVIDER), utc(2026, 12, 2)),
            StoredPrice(PricePoint(bond.listing, date(2026, 12, 3), D("0.97"), "EUR", False, "manual", PriceKind.MANUAL), utc(2026, 12, 3), person=CAROL),
            StoredPrice(PricePoint(bond.listing, date(2026, 12, 4), D("96"), "EUR", False, "boerse_frankfurt_latest", PriceKind.DERIVED), utc(2026, 12, 4))])
        b = await PSY.load_book(be.store, CAROL, [bond])
        return [b.prices.on(bond.id, date(2026, 12, d)).close for d in (2, 3, 4)], b.suspect
    closes, suspect = run(go())
    assert closes == [D("0.98"), D("0.97"), D("0.96")] and suspect == []        # a coherent series: no false 100x jump


def test_two_native_instruments_one_fed_in_fractions_one_in_percent_value_alike(be, bf):
    """Wealthfolio's `bf-isin-frac` hands over 0.86125; the native path stores 86.125 and the instrument's 0.01. Same valuation."""
    async def go():
        a, aa = await holding(be, CAROL, BOND, qty="1000", price="0.99", scale="0.01")
        b, ab = await holding(be, DAVE, FUND, kind="bond", qty="1000", price="0.99")
        s, _ = sync(be, bf, answer("86.125"))
        await s.run(CAROL, TODAY)
        await be.store.put_prices([StoredPrice(PricePoint(b.listing, TODAY, D("0.86125"), "EUR", False, "wealthfolio", PriceKind.PROVIDER), utc(2026, 12, 15))])
        for person, acct in ((CAROL, aa), (DAVE, ab)):
            await RC.recompute_account(be.store, person, acct, TODAY)
        async def snap(person, acct):
            return next(x for x in await be.store.snapshots(person, acct) if x.day == TODAY)
        return await snap(CAROL, aa), await snap(DAVE, ab)
    native, wrapper = run(go())
    assert native.positions_value == wrapper.positions_value == D("861.25") and native.total_value == wrapper.total_value


# ── export keeps the unit ────────────────────────────────────────────────────

def test_the_export_carries_a_non_default_unit_and_a_package_without_it_still_validates(monkeypatch):
    from finance_agent.native.portfolio import export as X
    from portfolio_switch_support import ACC, CAROL as C2, on, seed
    on(monkeypatch)
    b = make_backend("memory", monkeypatch)
    run(seed(b))
    insts = run(b.store.instruments(C2))
    assert insts and all(i.quote_scale == 1 for i in insts)
    plain = run(X.build_package(b.store, C2, now=datetime(2026, 12, 15, 9, tzinfo=timezone.utc)))
    assert b"quote_scale" not in plain["instruments.ndjson"]                       # unset: the package is byte-identical to before
    X.validate(plain, C2)
    run(INS.set_quote_scale(b.store, C2, insts[0].id, D("0.01")))
    files = run(X.build_package(b.store, C2, now=datetime(2026, 12, 15, 9, tzinfo=timezone.utc)))
    assert b'"quote_scale":"0.01"' in files["instruments.ndjson"].replace(b" ", b"")
    got = X.validate(files, C2)
    assert sorted(i.quote_scale for i, _ in got.instruments) == sorted([D("0.01")] + [D(1)] * (len(insts) - 1))


# ── the one-time CSV quote import (the backfill that needs no provider) ──────

CSV = ("date,isin_or_symbol,price,currency\n"
       "2026-12-02,{b},0.9931,EUR\n2026-12-03,{b},0.9912,\n2026-12-04,{f},11.41,EUR\n"
       "2026-12-05,ZZ000UNKN010,5,EUR\nnot-a-date,{b},1,EUR\n2026-12-06,{b},-1,EUR\n2999-01-01,{b},1,EUR\n").format(b=BOND, f=FUND)


def test_the_csv_import_backfills_manual_quotes_idempotently_and_reports_what_it_skipped(be):
    async def go():
        bond, ab = await holding(be, CAROL, BOND, scale="0.01")
        fund, af = await holding(be, DAVE, FUND, kind="fund", qty="10", price="11")
        plan = await QT.plan_quotes(be.store, CAROL, CSV.encode(), today=TODAY)
        assert await QT.commit_quotes(be.store, CAROL, plan) == 2
        again = await QT.plan_quotes(be.store, CAROL, CSV.encode(), today=TODAY)
        await QT.commit_quotes(be.store, CAROL, again)                                                         # a second time: same rows
        rows = await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, CAROL)
        dave_rows = await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, DAVE)
        book = await PSY.load_book(be.store, CAROL, [bond])
        return plan, rows, dave_rows, book, (await be.store.account(CAROL, ab)).dirty_from, bond.id
    plan, rows, dave_rows, book, dirty, bond_id = run(go())
    assert plan.summary() == {"rows": 2, "bad": 3, "unknown_identifier": 2, "instruments": 1}
    assert plan.bad_lines == [6, 7, 8] and plan.unknown_lines == [4, 5]       # line numbers of the file, header = 1
    assert [(r.point.day, r.point.close, r.point.kind, r.point.source) for r in rows] == [
        (date(2026, 12, 2), D("0.9931"), PriceKind.MANUAL, "manual"), (date(2026, 12, 3), D("0.9912"), PriceKind.MANUAL, "manual")]
    assert dave_rows == [] and dirty is not None                     # the person's own word, dirtying from the first imported day
    assert book.prices.on(bond_id, date(2026, 12, 2)).close == D("0.9931")      # stored as given: the scale never touches a manual row


def test_the_csv_needs_its_header_a_known_kind_and_a_sane_size(be):
    async def go(data, **kw):
        return await QT.plan_quotes(be.store, CAROL, data, **kw)
    for data, kw in ((b"a,b,c\n1,2,3\n", {}), (b"", {}), (CSV.encode(), {"kind": "provider"}), (b"x" * (QT.MAX_BYTES + 1), {}),
                     (CSV.encode(), {"factor": D(0)})):
        with pytest.raises(Exception):
            run(go(data, **kw))


def test_a_percent_file_can_be_turned_into_fractions_with_a_factor(be):
    async def go():
        bond, _ = await holding(be, CAROL, BOND)
        plan = await QT.plan_quotes(be.store, CAROL, f"date,isin_or_symbol,price,currency\n2026-12-02,{BOND},99.31,EUR\n".encode(),
                                    factor=D("0.01"), today=TODAY)
        return [p.point.close for _, p in plan.rows]
    assert run(go()) == [D("0.9931")]


def test_the_cli_commands_quotes_scale_and_the_dry_run_plan(be, tmp_path, bf, monkeypatch):
    from finance_agent.native.portfolio import cli
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_PG_DSN", "postgresql://fake")
    lines = []
    f = tmp_path / "q.csv"
    f.write_text(CSV)
    async def go():
        bond, _ = await holding(be, CAROL, BOND)
        env = dict(__import__("os").environ)
        rc = {}
        rc["scale"] = await cli.run(["instrument", "scale", "--person", CAROL, "--instrument", bond.id, "--value", "percent"], store=be.store, out=lines.append, env=env)
        rc["preview"] = await cli.run(["quotes", "preview", "--person", CAROL, "--file", str(f)], store=be.store, out=lines.append, env=env)
        n0 = len(await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, CAROL))
        rc["commit"] = await cli.run(["quotes", "commit", "--person", CAROL, "--file", str(f)], store=be.store, out=lines.append, env=env)
        n1 = len(await be.store.prices(bond.listing, date(2026, 12, 1), TODAY, CAROL))
        s, net = sync(be, bf, answer())
        rc["dry"] = await cli.run(["sync", "--person", CAROL, "--dry-run", "--today", "2026-12-15"], store=be.store, registry=s.registry, out=lines.append, env=env)
        return rc, n0, n1, net
    rc, n0, n1, net = run(go())
    assert rc == {"scale": 0, "preview": 1, "commit": 1, "dry": 0} and (n0, n1) == (0, 2) and net.requests == []
    assert any(l.startswith("plan latest") for l in lines) and any('"quote_scale": "0.01"' in l for l in lines)


# ── the migration ────────────────────────────────────────────────────────────

def test_the_unit_column_is_an_additive_idempotent_migration_with_a_rollback_of_its_own():
    import re
    from finance_agent.native.portfolio import store as PS
    up = "\n".join(l for l in PS.SCHEMA_SCALE_FILE.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("--"))
    down = "\n".join(l for l in PS.ROLLBACK_SCALE_FILE.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("--"))
    assert "ADD COLUMN IF NOT EXISTS quote_scale numeric(20, 8) NOT NULL DEFAULT 1" in up
    assert not re.search(r"\bDROP\b|\bDELETE\b|\bUPDATE\b|\bTRUNCATE\b", up)                    # never removes or rewrites what exists
    assert "DROP COLUMN IF EXISTS quote_scale" in down and not re.search(r"DROP TABLE", down)
    assert "quote_scale" in PS.SQL_SAVE_INSTRUMENT and "quote_scale" in PS.SQL_INSTRUMENTS


# ── the Wealthfolio-imported instrument really gets planned, and its price agrees with Wealthfolio's ──

@pytest.mark.parametrize("with_isin_field,mic", [(True, ""), (True, "XFRA"), (False, ""), (False, "XETR")])
def test_a_bond_imported_from_wealthfolio_is_planned_and_agrees_with_the_wrapper_price(be, bf, tmp_path, monkeypatch, with_isin_field, mic):
    """Wealthfolio's `bf-isin-frac` delivers 0.86125; the native side stores 86.125 with a 0.01 unit. The two must meet in the parity
    price layer, and the instrument as the importer builds it (symbol = ISIN, with or without an `isin` field) must be asked at all."""
    import portfolio_parity_support as PP
    from finance_agent.native.portfolio import parity as PAR
    from finance_agent.native.portfolio import wf_import as WI
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_ENABLED", "1")
    monkeypatch.setenv("FINANCE_PORTFOLIO_BOUNDARIES_FILE", str(tmp_path / "boundaries.json"))
    env = {"FINANCE_NATIVE_ENABLED": "1", "FINANCE_PORTFOLIO_ENABLED": "1", WI.ENV_BOUNDARIES: str(tmp_path / "boundaries.json")}

    def wf(id, day, typ, **kw):
        r = {"id": id, "date": day + "T00:00:00Z", "activityType": typ, "currency": "EUR", "accountId": PP.REF, "isDraft": False}
        r.update(kw)
        return r
    bond = dict(assetId="wf-bond-1", assetSymbol=BOND, symbolName="Invented Bond", exchangeMic=mic, quoteCcy="EUR")
    if with_isin_field:
        bond["isin"] = BOND
    rows = [wf("b-1", "2026-02-01", "DEPOSIT", amount=5000), wf("b-2", "2026-02-10", "BUY", quantity=1000, unitPrice="0.99", **bond)]

    async def go():
        w = await PP.make_world(be, PP.FakeWealthfolio({PP.REF: rows}))
        await PP.run_import(w, env=env, create=True)
        (inst,) = await be.store.instruments(CAROL)
        await INS.set_quote_scale(be.store, CAROL, inst.id, INS.parse_scale("percent"))
        net = Net().reply(ok(answer("86.125")))
        install(net)
        r = R.Registry([bf], ledger=MemoryMarketLedger(), clock=Clock())                 # the REAL symbol map, not a test double
        s = PSY.PriceSync(be.store, r, clock=lambda: utc(2026, 12, 15))
        planned = [pl.key for _, pl in await s.plan_latest(CAROL, TODAY)]
        rep = await s.run(CAROL, TODAY)
        w.fake.quote["wf-bond-1"] = {TODAY: D("0.86125")}                                  # what the wrapper's price source hands over
        par = await PAR.compare(w.fake, w.store, w.aliases, CAROL, WI.Boundary(PP.BOUNDARY), [PP.REF], to=TODAY, today=TODAY, tol=PAR.Tolerances(), env=env)
        return inst, planned, rep, net, par
    inst, planned, rep, net, par = run(go())
    assert planned == [inst.listing] and len(net.requests) == 1 and latest_outcomes(rep) == ["ok"]
    assert dict(net.requests[0].url.params) == {"isin": BOND, "mic": mic or "XFRA"}
    assert par.compared.get("prices", 0) >= 1 and [d for d in par.differences if d.layer == "prices"] == []
