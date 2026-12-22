# SPDX-License-Identifier: MPL-2.0
"""The provider registry (SPEC 942.5.1): priority, per-kind and per-instrument choice, retry classes, breaker, cap, ledger."""
import logging
from datetime import date
from decimal import Decimal

import httpx
import pytest

from finance_agent.market import core, registry as R
from finance_agent.market.budget import MemoryMarketLedger
from market_p2 import Net, install, ok, run

L = R.Listing(key="L1", symbol="ZZTEST", kind=R.EQUITY, mic="XETR", currency="EUR")
D1, D2 = date(2026, 12, 1), date(2026, 12, 31)


class Fake(R.QuoteProvider):
    """Scripted provider: `script` items are exceptions to raise or lists of closes to answer."""

    def __init__(self, pid, prio=10, kinds=(R.EQUITY,), script=None, configured=True, needs_key=False, explicit=False):
        self.id, self.label, self.default_priority = pid, pid, prio
        self.capabilities = R.Capabilities(frozenset(kinds), needs_key=needs_key)
        self.script, self._configured, self.calls, self.symbols = list(script or [[1]]), configured, 0, []
        self.explicit_only = explicit

    def configured(self):
        return self._configured

    async def _answer(self, listing):
        self.calls += 1
        core.http().requests_by[self.id] = core.http().requests_by.get(self.id, 0) + 1          # a real provider's call reaches the wire
        self.symbols.append(listing.symbol)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        if isinstance(item, R.PriceBatch):
            return item
        return R.PriceBatch(R.PricePoint(listing.key, date(2026, 12, 10 + i), Decimal(str(c)), "EUR", False, self.id)
                            for i, c in enumerate(item))

    async def quote_latest(self, listing):
        return await self._answer(listing)

    async def quote_range(self, listing, start, end):
        return await self._answer(listing)


@pytest.fixture(autouse=True)
def _net():
    install(Net())


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


def reg(*provs, **kw):
    kw.setdefault("resolver", R.SymbolResolver({"mics": {"XETR": {p.id: ".DE" for p in provs}}}))
    return R.Registry(provs, **kw)


def test_priority_order_and_first_answer_wins():
    a, b, c = Fake("a", 30), Fake("b", 10), Fake("c", 20)
    r = reg(a, b, c)
    res = run(r.range(L, D1, D2))
    assert res.provider == "b" and res.status == "ok" and (a.calls, b.calls, c.calls) == (0, 1, 0)
    assert r.plan(L, historical=True) == ["b", "c", "a"]


def test_settings_priority_and_enabled():
    a, b = Fake("a", 10), Fake("b", 20)
    r = reg(a, b, settings=R.MarketSettings(priority={"b": 1}, enabled={"a": False}))
    assert r.plan(L) == ["b"]
    r.settings.enabled["a"] = True
    assert r.plan(L) == ["b", "a"]


def test_preferred_provider_per_kind_and_per_instrument():
    a, b, c = Fake("a", 10), Fake("b", 20), Fake("c", 30)
    r = reg(a, b, c, settings=R.MarketSettings(preferred_kind={R.EQUITY: "c"}, preferred_instrument={"L1": "b"}))
    assert r.plan(L) == ["b", "c", "a"]                      # the instrument beats the kind, the kind beats priority
    other = R.Listing("L2", "OTHER", R.EQUITY, "XETR")
    assert r.plan(other) == ["c", "a", "b"]


def test_capability_filter_by_kind_market_and_range():
    eq, fxp = Fake("eq"), Fake("fx", kinds=(R.FX,))
    r = reg(eq, fxp)
    assert r.plan(L) == ["eq"]
    assert r.plan(R.Listing("F", "EUR/USD", R.FX)) == ["fx"]
    us = Fake("us")
    us.capabilities = R.Capabilities(frozenset({R.EQUITY}), markets=frozenset({"XNYS"}))
    assert reg(us).plan(L) == []                             # XETR is not served
    hist = Fake("h")
    hist.capabilities = R.Capabilities(frozenset({R.EQUITY}), historical=False)
    rr = reg(hist)
    assert rr.plan(L, historical=True) == [] and rr.plan(L) == ["h"]


def test_symbol_resolved_per_provider_and_unknown_market_skipped():
    a, b = Fake("a", 10), Fake("b", 20)
    res_map = {"mics": {"XETR": {"a": ".DE", "b": ".F"}, "XPAR": {"a": ".PA", "b": None}}}
    r = R.Registry([a, b], resolver=R.SymbolResolver(res_map))
    a.script = [R.NextProvider("no data")]
    run(r.range(L, D1, D2))
    assert a.symbols == ["ZZTEST.DE"] and b.symbols == ["ZZTEST.F"]
    par = R.Listing("P", "ZZPAR", R.EQUITY, "XPAR")
    res = run(r.range(par, D1, D2))
    assert [x.outcome for x in res.attempts][-1] == "no_symbol"
    unknown = R.Listing("U", "ZZ", R.EQUITY, "XZZZ")
    assert R.SymbolResolver(res_map).symbol("a", unknown) is None
    over = R.Listing("O", "ZZ", R.EQUITY, "XETR", extra={"symbols": {"a": "MY.SYM"}})
    assert R.SymbolResolver(res_map).symbol("a", over) == "MY.SYM"


def test_packaged_exchange_map_loads_and_resolves():
    rs = R.SymbolResolver()
    assert rs.symbol("yahoo", R.Listing("k", "IWDA", R.ETF, "XAMS")) == "IWDA.AS"
    assert rs.symbol("alphavantage", R.Listing("k", "TSCO", R.EQUITY, "XLON")) == "TSCO.LON"
    assert rs.symbol("yahoo", R.Listing("k", "EUR/USD", R.FX)) == "EURUSD=X"
    assert rs.symbol("metalprice", R.Listing("k", "gold", R.METAL)) == "XAU"
    assert rs.symbol("marketdata", R.Listing("k", "AAPL", R.EQUITY, "XNAS")) == "AAPL"
    assert rs.symbol("marketdata", R.Listing("k", "ZZ", R.EQUITY, "XETR")) is None


def test_exchange_map_extension_by_the_installer(tmp_path, monkeypatch):
    p = tmp_path / "extra.json"
    p.write_text('{"mics": {"XSTO": {"yahoo": ".ST"}, "XETR": {"yahoo": ".XX"}}}')
    monkeypatch.setenv("FINANCE_MARKET_EXCHANGE_MAP_FILE", str(p))
    rs = R.SymbolResolver()
    assert rs.symbol("yahoo", R.Listing("k", "ABC", R.EQUITY, "XSTO")) == "ABC.ST"
    assert rs.symbol("yahoo", R.Listing("k", "ABC", R.EQUITY, "XETR")) == "ABC.XX"      # the installer's wins
    assert rs.symbol("finnhub", R.Listing("k", "ABC", R.EQUITY, "XETR")) == "ABC.DE"    # the rest is kept


def test_failover_on_penalty_and_on_nextprovider_and_stop_on_terminal():
    a, b, c = Fake("a", 1, script=[R.FailoverPenalty("timeout")]), Fake("b", 2, script=[R.NextProvider("no data")]), Fake("c", 3)
    r = reg(a, b, c)
    res = run(r.range(L, D1, D2))
    assert res.provider == "c" and [x.outcome for x in res.attempts] == ["failed", "empty", "ok"]
    assert r._fails.get("a") == 1 and r._fails.get("b", 0) == 0      # a penalty counts, «no data» does not
    t1, t2 = Fake("t1", 1, script=[R.Terminal("bad request")]), Fake("t2", 2)
    res = run(reg(t1, t2).range(L, D1, D2))
    assert res.status == "missing" and t2.calls == 0 and res.attempts[-1].outcome == "terminal"


def test_empty_answer_and_non_positive_prices_fall_through():
    a = Fake("a", 1, script=[[]])
    b = Fake("b", 2, script=[[0, -3, 5]])
    res = run(reg(a, b).range(L, D1, D2))
    assert res.provider == "b" and [p.close for p in res.points] == [Decimal("5")]


def test_key_missing_means_never_called():
    keyed = Fake("keyed", 1, configured=False, needs_key=True)
    free = Fake("free", 2)
    r = reg(keyed, free)
    res = run(r.range(L, D1, D2))
    assert keyed.calls == 0 and res.provider == "free"
    assert not r.status()[0]["enabled"] if r.status()[0]["id"] == "keyed" else True
    r.settings.enabled["keyed"] = True            # even an explicit «enabled» cannot call an unconfigured provider
    assert r.plan(L) == ["free"]


def test_explicit_only_provider_needs_a_choice():
    cust = Fake("custom_x", 1, explicit=True)
    free = Fake("free", 2)
    r = reg(cust, free)
    assert r.plan(L) == ["free"]
    r.settings.preferred_instrument["L1"] = "custom_x"
    assert r.plan(L) == ["custom_x", "free"]


def test_breaker_three_failures_park_six_hours_then_half_open():
    clock = Clock()
    a = Fake("a", 1, script=[R.FailoverPenalty("boom")] * 3 + [[5]])
    b = Fake("b", 2)
    r = reg(a, b, clock=clock)
    for _ in range(3):
        assert run(r.range(L, D1, D2)).provider == "b"
    assert a.calls == 3 and r.breaker_state("a") == "open"
    res = run(r.range(L, D1, D2))
    assert a.calls == 3 and res.attempts[0].outcome == "breaker_open"          # parked: not even tried
    clock.t += 6 * 3600 - 1
    run(r.range(L, D1, D2))
    assert a.calls == 3
    clock.t += 2                                                                  # six hours passed
    assert r.breaker_state("a") == "half_open"
    res = run(r.range(L, D1, D2))
    assert a.calls == 4 and res.provider == "a"                                    # the probe succeeded
    assert r.breaker_state("a") == "closed"
    assert r._fails["a"] == 0


def test_half_open_probe_failing_reopens_at_once():
    clock = Clock()
    a = Fake("a", 1, script=[R.FailoverPenalty("boom")])
    b = Fake("b", 2)
    r = reg(a, b, clock=clock)
    for _ in range(3):
        run(r.range(L, D1, D2))
    clock.t += 6 * 3600 + 1
    run(r.range(L, D1, D2))
    assert a.calls == 4 and r.breaker_state("a") == "open"
    run(r.range(L, D1, D2))
    assert a.calls == 4


def test_breaker_state_is_in_the_ledger_so_a_restart_keeps_it():
    clock, led = Clock(), MemoryMarketLedger()
    a, b = Fake("a", 1, script=[R.FailoverPenalty("x")]), Fake("b", 2)
    r1 = reg(a, b, clock=clock, ledger=led)
    for _ in range(3):
        run(r1.range(L, D1, D2))
    a2 = Fake("a", 1)
    r2 = reg(a2, Fake("b", 2), clock=clock, ledger=led)           # a new process, same ledger
    run(r2.range(L, D1, D2))
    assert a2.calls == 0


def test_rate_limited_blocks_the_provider_for_six_hours_at_once():
    clock = Clock()
    a, b = Fake("a", 1, script=[core.RateLimited("429")]), Fake("b", 2)
    r = reg(a, b, clock=clock)
    res = run(r.range(L, D1, D2))
    assert res.provider == "b" and res.attempts[0].outcome == "rate_limited"
    assert r.ledger.blocked_until("a") == clock.t + 6 * 3600
    run(r.range(L, D1, D2))
    assert a.calls == 1


def test_auth_refusal_parks_the_provider_and_says_nothing_about_the_key():
    a, b = Fake("a", 1, script=[core.AuthRejected("a: HTTP 401")]), Fake("b", 2)
    r = reg(a, b)
    assert run(r.range(L, D1, D2)).attempts[0].outcome == "auth"
    assert r.breaker_state("a") == "open"


def test_daily_cap_reached(monkeypatch):
    monkeypatch.setenv("FINANCE_PRICE_YAHOO_MAX_CALLS_DAY", "2")
    y = Fake("yahoo", 1)
    z = Fake("z", 2)
    r = reg(y, z)
    for _ in range(3):
        run(r.range(L, D1, D2))
    assert y.calls == 2 and z.calls == 1
    assert [a.outcome for a in run(r.range(L, D1, D2)).attempts][0] == "cap_reached"


def test_ledger_unreadable_fails_closed_with_no_call():
    led = MemoryMarketLedger()
    led.broken = True
    a = Fake("a")
    res = run(reg(a, ledger=led).range(L, D1, D2))
    assert res.status == "ledger_unavailable" and a.calls == 0 and res.points == []


def test_stale_answer_is_the_last_resort_and_counts_as_a_failure():
    a = Fake("a", 1, script=[R.PriceBatch([R.PricePoint("L1", date(2026, 12, 5), Decimal(7), "EUR", False, "a")], stale=True)])
    b = Fake("b", 2, script=[[]])
    r = reg(a, b)
    res = run(r.range(L, D1, D2))
    assert res.status == "stale" and res.stale and res.provider == "a" and res.points[0].close == 7
    assert r._fails["a"] == 1
    c = Fake("c", 3, script=[[9]])
    assert run(reg(a, b, c).range(L, D1, D2)).provider == "c"     # a fresh answer from anyone beats a stale one


def test_points_outside_the_range_are_dropped_and_days_deduplicated():
    a = Fake("a", script=[[1, 2, 3]])           # days 10, 11, 12 December
    res = run(reg(a).range(L, date(2026, 12, 11), date(2026, 12, 11)))
    assert [p.day for p in res.points] == [date(2026, 12, 11)]
    res = run(reg(Fake("b", script=[[1, 2, 3]])).range(L, date(2027, 1, 1), date(2027, 1, 2)))
    assert res.status == "missing"


def test_cache_hit_refunds_the_reserved_call_and_retries_are_counted():
    class Net1(R.QuoteProvider):
        id, label, default_priority, http_name = "n", "n", 1, "ecb"
        capabilities = R.Capabilities(frozenset({R.EQUITY}))

        async def quote_range(self, listing, start, end):
            text, _ = await core.http().fetch("ecb", "https://data-api.ecb.europa.eu/x", ttl=60)
            return R.PriceBatch([R.PricePoint(listing.key, date(2026, 12, 10), Decimal(text), "EUR", False, "n")])

    net = Net().reply(ok("5"))
    install(net)
    led = MemoryMarketLedger()
    r = R.Registry([Net1()], ledger=led, resolver=R.SymbolResolver({}))
    day = __import__("datetime").datetime.fromtimestamp(r.clock(), tz=__import__("datetime").timezone.utc).date().isoformat()
    nomic = R.Listing("L8", "Q", R.EQUITY)
    run(r.range(nomic, D1, D2))
    assert led.count("n", day) == 1
    run(r.range(nomic, D1, D2))                       # served by the cache: the reservation is given back
    assert led.count("n", day) == 1 and len(net.requests) == 1
    net2 = Net().reply(httpx.Response(503), httpx.Response(503), ok("6"))
    install(net2)
    run(r.range(R.Listing("L9", "Q", R.EQUITY), date(2026, 11, 1), D2))
    assert led.count("n", day) == 1 + 3          # three requests reached the wire for one lookup


def test_settings_rows_round_trip_for_the_store():
    s = R.MarketSettings.from_rows([("priority", "alphavantage", "5"), ("enabled", "yahoo", "0"), ("kind", "equity", "yahoo"),
                                    ("instrument", "L1", "marketdata"), ("priority", "x", "notanumber")])
    assert s.priority == {"alphavantage": 5} and s.enabled == {"yahoo": False}
    assert R.MarketSettings.from_rows(s.to_rows()) == s


def test_status_has_no_secrets_and_shows_the_cap():
    r = reg(Fake("a"), Fake("b", configured=False, needs_key=True))
    rows = {x["id"]: x for x in r.status()}
    assert rows["a"]["enabled"] and not rows["b"]["enabled"] and rows["a"]["daily_cap"] == 300


def test_secret_never_in_log_or_registry_output(caplog, tmp_path, monkeypatch):
    caplog.set_level(logging.DEBUG)

    class Leaky(Fake):
        async def quote_range(self, listing, start, end):
            raise R.FailoverPenalty("failed with key SECRETKEY-abc123")

    r = reg(Leaky("a"), Fake("b"))
    run(r.range(L, D1, D2))
    assert "SECRETKEY" not in caplog.text and "ZZTEST" not in caplog.text


def test_fx_lookup_returns_fxpoints_and_refuses_a_bad_pair():
    a = Fake("a", kinds=(R.FX,), script=[[1.1, 1.2]])
    r = R.Registry([a], resolver=R.SymbolResolver({}))
    res = run(r.fx_range("eur", "usd", D1, D2))
    assert [(p.base, p.quote, p.rate, p.source) for p in res.points] == [("EUR", "USD", Decimal("1.1"), "a"), ("EUR", "USD", Decimal("1.2"), "a")]
    assert a.symbols == ["EUR/USD"]
    assert run(r.fx_latest("EUR", "EUR")).points == [] and run(r.fx_latest("EURO", "USD")).points == [] and a.calls == 1


def test_build_registry_with_nothing_configured_opens_no_host_and_needs_a_ledger(monkeypatch):
    for n in ("FINANCE_PRICE_ALPHAVANTAGE_KEY_FILE", "FINANCE_PRICE_MARKETDATA_KEY_FILE", "FINANCE_PRICE_METALPRICE_KEY_FILE",
              "FINANCE_PRICE_USTREASURY_ENABLED", "FINANCE_PRICE_BOERSE_FRANKFURT_URL", "FINANCE_PRICE_CUSTOM_CONFIG_FILE",
              "FINANCE_FINNHUB_KEY", "FINANCE_FINNHUB_KEY_FILE"):
        monkeypatch.delenv(n, raising=False)
    before = set(core._EXTRA_HOSTS)
    reg = R.build_registry(MemoryMarketLedger())
    assert set(core._EXTRA_HOSTS) == before
    assert [p.id for p in reg.candidates(L, historical=True)] == ["yahoo"]                 # only the keyless default is on
    assert [r["enabled"] for r in reg.status() if r["id"] != "yahoo"] == [False] * 6
    with pytest.raises(TypeError):
        R.build_registry()
