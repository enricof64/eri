# SPDX-License-Identifier: MPL-2.0
"""Each adapter parsed from a hand-written, invented fixture (shapes from the providers' public documentation),
through httpx.MockTransport only. No live call. Symbols and values are invented."""
import logging
from datetime import date
from decimal import Decimal

import httpx
import pytest

from finance_agent.market import core, registry as R
from finance_agent.market.providers import alphavantage, boerse_frankfurt, builtin, marketdata_app, metalprice, ustreasury
from market_p2 import KEY, Net, fx, hosts_reset, install, key_file, ok, run  # noqa: F401

D1, D2 = date(2026, 12, 1), date(2026, 12, 31)
EQ = R.Listing("L1", "ZZTEST", R.EQUITY, "XNAS", currency="USD")


def keyed(monkeypatch, tmp_path, env, cls):
    monkeypatch.setenv(env, key_file(tmp_path))
    p = cls()
    p.open_hosts()
    return p


@pytest.fixture
def av(monkeypatch, tmp_path):
    return keyed(monkeypatch, tmp_path, "FINANCE_PRICE_ALPHAVANTAGE_KEY_FILE", alphavantage.AlphaVantage)


@pytest.fixture
def md(monkeypatch, tmp_path):
    return keyed(monkeypatch, tmp_path, "FINANCE_PRICE_MARKETDATA_KEY_FILE", marketdata_app.MarketDataApp)


@pytest.fixture
def mp(monkeypatch, tmp_path):
    return keyed(monkeypatch, tmp_path, "FINANCE_PRICE_METALPRICE_KEY_FILE", metalprice.MetalPrice)


# ── Alpha Vantage ────────────────────────────────────────────────────────────

def test_alphavantage_daily_parses_into_pricepoints(av):
    net = Net().reply(ok(fx("alphavantage_daily.json")))
    h = install(net)
    lst = R.Listing("L1", "ZZTEST.DEX", R.EQUITY, currency="EUR")
    b = run(av.quote_range(lst, date(2026, 12, 10), D2))
    assert [(p.day, p.close, p.currency, p.adjusted, p.source, p.kind) for p in b] == [
        (date(2026, 12, 10), Decimal("101.0000"), "EUR", False, "alphavantage", "provider"),
        (date(2026, 12, 11), Decimal("102.5000"), "EUR", False, "alphavantage", "provider")]
    assert all(p.listing == "L1" for p in b)
    q = net.requests[0].url.params
    assert q["function"] == "TIME_SERIES_DAILY" and q["outputsize"] == "compact"      # `full` is premium
    assert run(av.quote_latest(lst))[0].close == Decimal("102.5000") and len(net.requests) == 1   # shared cache


def test_alphavantage_key_is_only_a_secret_parameter(av):
    net = Net().reply(ok(fx("alphavantage_daily.json")))
    h = install(net)
    run(av.quote_range(R.Listing("L1", "ZZTEST", R.EQUITY, currency="EUR"), D1, D2))
    assert net.requests[0].url.params["apikey"] == KEY                               # on the wire, as the provider requires
    assert all(KEY not in repr(s) for s in h.sent)                                  # not in the sent log
    assert h.cache._db.execute("SELECT COUNT(*) FROM kv WHERE k LIKE ? OR v LIKE ?", (f"%{KEY}%", f"%{KEY}%")).fetchone()[0] == 0


def test_alphavantage_key_is_masked_in_the_httpx_log(av, caplog):
    caplog.set_level(logging.INFO)
    install(Net().reply(ok(fx("alphavantage_daily.json"))))
    run(av.quote_range(R.Listing("L1", "ZZTEST", R.EQUITY, currency="EUR"), D1, D2))
    assert "apikey=***" in caplog.text and KEY not in caplog.text


def test_alphavantage_fx(av):
    install(Net().reply(ok(fx("alphavantage_fx.json"))))
    b = run(av.quote_latest(R.Listing("F", "EUR/USD", R.FX)))
    assert b[0].close == Decimal("1.1050") and b[0].currency == "USD"
    with pytest.raises(R.Terminal):
        run(av.quote_latest(R.Listing("F", "EURO", R.FX)))


def test_alphavantage_limit_message_is_a_rate_limit_and_is_not_cached(av):
    net = Net().reply(ok(fx("alphavantage_limit.json")), ok(fx("alphavantage_daily.json")))
    install(net)
    lst = R.Listing("L1", "ZZTEST", R.EQUITY, currency="EUR")
    with pytest.raises(core.RateLimited):
        run(av.quote_range(lst, D1, D2))
    assert len(run(av.quote_range(lst, D1, D2))) == 3 and len(net.requests) == 2       # the error body was not kept


def test_alphavantage_other_answers(av):
    lst = R.Listing("L1", "ZZTEST", R.EQUITY, currency="EUR")
    for body, exc in [('{"Error Message": "Invalid API call."}', R.NextProvider),
                      ('{"Information": "This is a premium endpoint"}', R.NextProvider),
                      ('{"Information": "the parameter apikey is invalid or missing"}', R.AuthFailed),
                      ("{}", R.FailoverPenalty), ("[]", R.FailoverPenalty), ("not json", R.FailoverPenalty)]:
        install(Net().reply(ok(body)))
        with pytest.raises(exc):
            run(av.quote_range(lst, D1, D2))
    install(Net().reply(ok(fx("alphavantage_daily.json"))))
    with pytest.raises(R.NextProvider):                                 # no currency known: the series carries none
        run(av.quote_range(R.Listing("L1", "ZZTEST", R.EQUITY), D1, D2))
    with pytest.raises(R.Terminal):
        run(av.quote_range(R.Listing("L1", "bad symbol!", R.EQUITY, currency="EUR"), D1, D2))


def test_alphavantage_empty_series_is_empty_not_an_error(av):
    install(Net().reply(ok('{"Meta Data": {}, "Time Series (Daily)": {}}')))
    assert run(av.quote_range(R.Listing("L1", "ZZTEST", R.EQUITY, currency="EUR"), D1, D2)) == []


# ── MarketData.app ───────────────────────────────────────────────────────────

def test_marketdata_candles_raw_closes_bearer_header(md):
    net = Net().reply(ok(fx("marketdata_candles.json")))
    h = install(net)
    b = run(md.quote_range(EQ, D1, D2))
    assert [(p.day.isoformat(), p.close) for p in b] == [("2026-12-09", Decimal("10.25")), ("2026-12-10", Decimal("10.5")),
                                                          ("2026-12-11", Decimal("10.75"))]
    assert all(not p.adjusted and p.currency == "USD" and p.source == "marketdata" for p in b)
    req = net.requests[0]
    assert req.url.path == "/v1/stocks/candles/D/ZZTEST/"
    assert req.url.params["adjustsplits"] == "false" and req.url.params["adjustdividends"] == "false"
    assert req.url.params["from"] == "2026-12-01" and "token" not in req.url.params
    assert req.headers["authorization"] == f"Bearer {KEY}" and KEY not in str(req.url)
    assert all(KEY not in repr(s) for s in h.sent)


def test_marketdata_latest_uses_countback_and_no_data_is_empty(md):
    net = Net().reply(ok(fx("marketdata_nodata.json")))
    install(net)
    assert run(md.quote_latest(EQ)) == []
    assert net.requests[0].url.params["countback"] == "1"
    install(Net().reply(httpx.Response(404, text="")))
    with pytest.raises(core.NotFound):
        run(md.quote_range(EQ, D1, D2))


def test_marketdata_errors(md):
    for body in ('{"s": "error", "errmsg": "bad"}', "not json", '{"s": "ok", "t": [1], "c": []}', '{"s": "ok"}'):
        install(Net().reply(ok(body)))
        with pytest.raises(R.FailoverPenalty):
            run(md.quote_range(EQ, D1, D2))
    install(Net().reply(httpx.Response(429), httpx.Response(429), httpx.Response(429)))
    with pytest.raises(core.RateLimited):
        run(md.quote_range(EQ, D1, D2))


def test_marketdata_us_only_by_capability():
    reg = R.Registry([marketdata_app.MarketDataApp()], resolver=R.SymbolResolver())
    assert reg.plan(R.Listing("x", "ZZ", R.EQUITY, "XETR")) == []


# ── metals ───────────────────────────────────────────────────────────────────

def test_metalprice_latest_and_one_request_for_all_metals(mp):
    net = Net().reply(ok(fx("metalprice_latest.json")))
    h = install(net)
    gold = R.Listing("G", "gold", R.METAL, currency="EUR")
    silver = R.Listing("S", "silver", R.METAL, currency="EUR")
    g = run(mp.quote_latest(gold))
    s = run(mp.quote_latest(silver))
    assert g[0].close == Decimal("2500.0") and g[0].currency == "EUR" and g[0].day == date(2026, 12, 11)
    assert s[0].close == Decimal("50.0")
    assert len(net.requests) == 1                                           # shared by every asset through the cache
    q = net.requests[0]
    assert q.headers["x-api-key"] == KEY and "api_key" not in q.url.params and KEY not in str(q.url)
    assert q.url.params["currencies"] == "XAU,XAG,XPT,XPD" and q.url.params["base"] == "EUR"
    assert all(KEY not in repr(x) for x in h.sent)


def test_metalprice_reciprocal_when_the_pair_key_is_absent(mp):
    install(Net().reply(ok('{"success": true, "base": "USD", "timestamp": 1796947200, "rates": {"XAU": 0.0005}}')))
    assert run(mp.quote_latest(R.Listing("G", "gold", R.METAL, currency="USD")))[0].close == Decimal(2000)


def test_metalprice_timeframe_range(mp):
    net = Net().reply(ok(fx("metalprice_timeframe.json")))
    install(net)
    b = run(mp.quote_range(R.Listing("G", "gold", R.METAL, currency="EUR"), date(2026, 12, 8), date(2026, 12, 10)))
    assert [(p.day.day, p.close) for p in b] == [(8, Decimal("2480.5")), (9, Decimal("2490.0")), (10, Decimal(2500))]
    assert net.requests[0].url.path == "/v1/timeframe" and net.requests[0].url.params["end_date"] == "2026-12-10"


def test_metalprice_error_codes(mp):
    g = R.Listing("G", "gold", R.METAL, currency="EUR")
    for code, exc in [(101, R.AuthFailed), (102, R.AuthFailed), (104, core.RateLimited), (105, core.RateLimited),
                      (201, R.Terminal), (300, R.NextProvider), (999, R.FailoverPenalty)]:
        install(Net().reply(ok('{"success": false, "error": {"code": %d, "info": "x"}}' % code)))
        with pytest.raises(exc):
            run(mp.quote_latest(g))
    net = Net().reply(ok(fx("metalprice_quota.json")), ok(fx("metalprice_latest.json")))
    install(net)
    with pytest.raises(core.RateLimited):
        run(mp.quote_latest(g))
    assert run(mp.quote_latest(g))[0].close == 2500 and len(net.requests) == 2        # the error was not cached
    with pytest.raises(R.NextProvider):
        run(mp.quote_latest(R.Listing("G", "copper", R.METAL, currency="EUR")))


def _metal_registry(mp):
    return R.Registry([mp], resolver=R.SymbolResolver())


def test_metal_valuation_for_precious_metal_beni(mp):
    net = Net().reply(ok(fx("metalprice_latest.json")))
    h = install(net)
    v = metalprice.MetalValuation(_metal_registry(mp))
    assert v.categories == ("precious_metal",) and v.id == "metalprice"
    # 100 g of gold of fineness 0.999 at 2,500 per troy ounce
    e = run(v.valuate({"metal": "gold", "weight": "100", "unit": "g", "fineness": "0.999", "currency": "EUR"}))
    assert e.amount == (Decimal(2500) * Decimal(100) / Decimal("31.1034768") * Decimal("0.999")).quantize(Decimal("0.01"))
    assert e.currency == "EUR" and e.method.startswith("spot price") and e.confidence == "medium"
    e2 = run(v.valuate({"metal": "silver", "weight": "2", "unit": "oz", "currency": "EUR"}))
    assert e2.amount == Decimal("100.00")                                              # 2 troy oz x 50
    assert len(net.requests) == 1                                                      # one request for every asset
    seen = str(net.requests[0].url) + repr(list(h.sent))
    assert "100" not in seen.replace("100000", "") and "0.999" not in seen and "weight" not in seen   # no weight or fineness leaves
    assert all(set(s[2]) <= {"base", "currencies"} and s[3] is None for s in h.sent)    # only a currency and the metal codes
    assert run(v.valuate({"metal": "gold", "weight": "-1", "unit": "g", "currency": "EUR"})) is None
    assert run(v.valuate({"metal": "gold", "weight": "1", "unit": "stone", "currency": "EUR"})) is None
    assert run(v.valuate({"metal": "gold", "weight": "1", "unit": "g", "fineness": "1.5", "currency": "EUR"})) is None


def test_metal_valuation_is_inside_the_call_budget(mp, monkeypatch):
    monkeypatch.setenv("FINANCE_PRICE_METALPRICE_MAX_CALLS_DAY", "2")
    net = Net().reply(ok(fx("metalprice_latest.json")))
    install(net)
    v = metalprice.MetalValuation(_metal_registry(mp))
    ref = {"metal": "gold", "weight": "1", "unit": "oz", "currency": "EUR"}
    days = [date(2026, 11, d) for d in (2, 3, 4, 5)]
    got = [run(v.valuate(ref, d)) for d in days]
    assert [g is not None for g in got] == [True, True, False, False]                  # the cap stops the loop, no more requests
    assert len(net.requests) == 2


def test_metal_valuation_historical_day_uses_the_dated_endpoint(mp):
    net = Net().reply(ok(fx("metalprice_latest.json")))
    install(net)
    e = run(metalprice.MetalValuation(_metal_registry(mp)).valuate(
        {"metal": "gold", "weight": "1", "unit": "oz", "currency": "EUR"}, date(2026, 11, 2)))
    assert net.requests[0].url.path == "/v1/2026-11-02" and e.as_of == date(2026, 11, 2)


def test_metal_valuation_without_a_key_is_not_configured(monkeypatch):
    monkeypatch.delenv("FINANCE_PRICE_METALPRICE_KEY_FILE", raising=False)
    with pytest.raises(core.NotConfigured):
        run(metalprice.MetalValuation(R.Registry([metalprice.MetalPrice()])).valuate(
            {"metal": "gold", "weight": "1", "unit": "g", "currency": "EUR"}))


# ── US Treasury ──────────────────────────────────────────────────────────────

@pytest.fixture
def ust(monkeypatch):
    monkeypatch.setenv("FINANCE_PRICE_USTREASURY_ENABLED", "1")
    p = ustreasury.UsTreasury()
    p.open_hosts()
    return p


def test_ustreasury_is_off_until_enabled(monkeypatch):
    monkeypatch.delenv("FINANCE_PRICE_USTREASURY_ENABLED", raising=False)
    assert not ustreasury.UsTreasury().configured()
    assert R.Registry([ustreasury.UsTreasury()]).plan(R.Listing("r", "UST:10Y", R.RATE)) == []


def test_ustreasury_curve_parse_and_rate_listing(ust):
    net = Net().reply(ok(fx("ustreasury_2026.xml")))
    install(net)
    b = run(ust.quote_range(R.Listing("r", "UST:10Y", R.RATE), D1, D2))
    assert [(p.day.day, p.close, p.currency, p.kind) for p in b] == [(10, Decimal("4.0"), "PCT", "provider"), (11, Decimal("5.0"), "PCT", "provider")]
    b6 = run(ust.quote_range(R.Listing("r6", "UST:6M", R.RATE), D1, D2))
    assert b6[-1].close == Decimal("4.2")
    assert net.requests[0].url.params["data"] == "daily_treasury_yield_curve" and net.requests[0].url.params["field_tdr_date_value"] == "2026"
    mid = run(ust.quote_range(R.Listing("r5", "UST:6Y", R.RATE), D1, D2))             # interpolated between 2Y and 10Y... 
    assert Decimal("4.4") < mid[-1].close < Decimal("5.0")
    with pytest.raises(R.Terminal):
        run(ust.quote_range(R.Listing("rx", "10Y", R.RATE), D1, D2))


def test_ustreasury_bond_price_is_derived_and_hand_checkable(ust):
    install(Net().reply(ok(fx("ustreasury_2026.xml"))))
    lst = R.Listing("b", "UST-ZZ", R.BOND, extra={"coupon": "4.0", "maturity": "2036-12-11"})
    b = run(ust.quote_range(lst, D1, D2))
    assert {p.kind for p in b} == {"derived"} and all(p.currency == "USD" for p in b)
    # day 2026-12-10: the 10-year par yield is 4.00 and the bond has ~10.0 years left with a 4.00 coupon: price close to par
    assert abs(b[0].close - 100) < Decimal("0.5")
    # day 2026-12-11: 5.00 yield with a 4.00 coupon: below par
    assert Decimal("91") < b[1].close < Decimal("93")      # about 8 years of duration x 1 point of yield


def test_price_from_yield_reference_values():
    f = ustreasury.price_from_yield
    # exactly one year, 4 % coupon, 4 % yield, settle on a coupon date: par, no accrued interest (worked by hand: 2/1.02 + 102/1.0404)
    assert f(date(2026, 2, 15), date(2027, 2, 15), 4.0, 4.0) == Decimal("100.0000")
    # a higher yield lowers the price, a lower one raises it
    assert f(date(2026, 2, 15), date(2027, 2, 15), 4.0, 5.0) < 100 < f(date(2026, 2, 15), date(2027, 2, 15), 4.0, 3.0)
    # zero coupon, 6 months bill at 4 % bond-equivalent: 100 / (1 + 0.04 * 181/365)
    assert f(date(2026, 1, 1), date(2026, 7, 1), 0.0, 4.0) == Decimal(str(round(100 / (1 + 0.04 * 181 / 365), 4)))
    # clean price excludes accrued interest: half-way through a period the dirty price is above the clean one by 1/2 coupon
    clean = f(date(2026, 5, 15), date(2027, 2, 15), 4.0, 4.0)
    assert Decimal("99.9") < clean < Decimal("100.1")
    assert f(date(2027, 3, 1), date(2027, 2, 15), 4.0, 4.0) is None and f(date(2026, 1, 1), date(2027, 1, 1), -1.0, 4.0) is None


def test_ustreasury_refuses_a_dtd_and_a_bomb(ust):
    install(Net().reply(ok(fx("ustreasury_bomb.xml"))))
    with pytest.raises(R.FailoverPenalty):
        run(ust.quote_range(R.Listing("r", "UST:10Y", R.RATE), D1, D2))
    for body in ("<feed", "", "<feed><entry/></feed>"):
        install(Net().reply(ok(body)))
        try:
            assert run(ust.quote_range(R.Listing("r", "UST:10Y", R.RATE), D1, D2)) == []
        except R.FailoverPenalty:
            pass


# ── Boerse Frankfurt ─────────────────────────────────────────────────────────

BF_URL = "https://prices.example.net/history/{isin}?mic={mic}&from={from}&to={to}"      # an invented installer endpoint
ISIN = "ZZ000TEST016"                                                                       # invented, passes the check digit


@pytest.fixture
def bf(monkeypatch):
    monkeypatch.setenv("FINANCE_PRICE_BOERSE_FRANKFURT_URL", BF_URL)
    p = boerse_frankfurt.BoerseFrankfurt()
    p.open_hosts()
    return p


def test_boerse_frankfurt_ships_no_endpoint_and_is_off_without_the_installers_url(monkeypatch):
    monkeypatch.delenv("FINANCE_PRICE_BOERSE_FRANKFURT_URL", raising=False)
    p = boerse_frankfurt.BoerseFrankfurt()
    assert not p.configured() and R.Registry([p]).plan(R.Listing("E", "Z", R.ETF, "XETR")) == []
    assert "boerse-frankfurt.de" not in open(boerse_frankfurt.__file__).read().split('"""', 2)[2]     # no hardcoded host in code
    for bad in ("http://x.example.net/{isin}", "https://x.example.net/{isin}/{secret}", "https://u:p@x.example.net/{isin}",
                "https://x.example.net:8443/{isin}", "https://10.1.2.3/{isin}", "https://{isin}.example.net/x", "nonsense"):
        monkeypatch.setenv("FINANCE_PRICE_BOERSE_FRANKFURT_URL", bad)
        assert not boerse_frankfurt.BoerseFrankfurt().configured()


def test_boerse_frankfurt_parses_when_the_installer_supplies_the_endpoint(bf):
    net = Net().reply(ok(fx("boerse_history.json")))
    install(net)
    lst = R.Listing("E", "ZZETF", R.ETF, "XETR", isin=ISIN)
    b = run(bf.quote_range(lst, D1, D2))
    assert [(p.day.day, p.close, p.currency) for p in b] == [(9, Decimal("50.5"), "EUR"), (10, Decimal("51.25"), "EUR")]   # close 0 dropped
    u = net.requests[0].url
    assert u.host == "prices.example.net" and u.path == f"/history/{ISIN}" and dict(u.params) == {"mic": "XETR", "from": "2026-12-01", "to": "2026-12-31"}


def test_boerse_frankfurt_needs_an_isin_and_survives_garbage(bf):
    install(Net().reply(ok(fx("boerse_history.json"))))
    with pytest.raises(R.NextProvider):
        run(bf.quote_range(R.Listing("E", "ZZETF", R.ETF, "XETR"), D1, D2))
    with pytest.raises(R.NextProvider):
        run(bf.quote_range(R.Listing("E", "ZZETF", R.ETF, "XETR", isin="ZZ000TEST011"), D1, D2))     # bad check digit
    lst = R.Listing("E", "ZZETF", R.ETF, "XETR", isin=ISIN)
    for body in ("<html>blocked</html>", '{"data": "x"}', "{}"):
        install(Net().reply(ok(body)))
        with pytest.raises(R.FailoverPenalty):
            run(bf.quote_range(lst, D1, D2))
    install(Net().reply(httpx.Response(403, text="")))
    with pytest.raises(core.AuthRejected):
        run(bf.quote_range(lst, D1, D2))


# ── Yahoo and Finnhub wrappers ───────────────────────────────────────────────

def test_yahoo_wrapper_keeps_the_free_default(monkeypatch):
    net = Net().reply(ok(fx("yahoo_chart.json")))
    install(net)
    y = builtin.YahooProvider()
    assert y.configured() and not y.capabilities.needs_key and y.default_priority == 10
    b = run(y.quote_range(R.Listing("E", "ZZTEST.DE", R.ETF, currency="EUR"), date(2026, 12, 1), D2))
    assert [(p.day.day, p.close) for p in b] == [(8, Decimal("29.0")), (9, Decimal("29.5")), (11, Decimal("30.5"))]   # null close skipped
    assert all(p.adjusted and p.currency == "EUR" and p.source == "yahoo" for p in b)
    assert net.requests[0].url.params["range"] in ("1mo", "5d", "3mo")
    lat = run(y.quote_latest(R.Listing("E", "ZZTEST.DE", R.ETF)))
    assert lat[0].close == Decimal("30.5") and lat[0].day == date(2026, 12, 11)


def test_yahoo_through_the_registry_with_the_symbol_map():
    net = Net().reply(ok(fx("yahoo_chart.json")))
    install(net)
    r = R.Registry([builtin.YahooProvider()], resolver=R.SymbolResolver())
    res = run(r.range(R.Listing("E", "ZZTEST", R.ETF, "XETR", currency="EUR"), date(2026, 12, 1), D2))
    assert res.provider == "yahoo" and len(res.points) == 3 and net.requests[0].url.path.endswith("/ZZTEST.DE")


def test_finnhub_wrapper_latest(monkeypatch, tmp_path):
    monkeypatch.setenv("FINANCE_FINNHUB_KEY_FILE", key_file(tmp_path))
    f = builtin.FinnhubProvider()
    f.open_hosts()
    net = Net().reply(ok(fx("finnhub_quote.json")))
    h = install(net)
    b = run(f.quote_latest(R.Listing("L", "ZZTEST", R.EQUITY, "XNAS")))
    assert b[0].close == Decimal("187.25") and b[0].currency == "USD" and b[0].day == date(2026, 12, 11)
    assert net.requests[0].headers["x-finnhub-token"] == KEY and KEY not in str(net.requests[0].url)
    assert all(KEY not in repr(s) for s in h.sent)
    install(Net().reply(ok('{"c": 0, "d": null, "dp": null, "h": 0, "l": 0, "o": 0, "pc": 0, "t": 0}')))
    assert run(f.quote_latest(R.Listing("L", "ZZNONE", R.EQUITY, "XNAS"))) == []
    assert not f.capabilities.historical


# ── keys: opt-in, host file only, never leaked ──────────────────────────────

KEYED = [(alphavantage.AlphaVantage, "FINANCE_PRICE_ALPHAVANTAGE_KEY"), (marketdata_app.MarketDataApp, "FINANCE_PRICE_MARKETDATA_KEY"),
         (metalprice.MetalPrice, "FINANCE_PRICE_METALPRICE_KEY")]


@pytest.mark.parametrize("cls,env", KEYED)
def test_no_key_file_means_unavailable_and_never_called(cls, env, monkeypatch):
    monkeypatch.delenv(env + "_FILE", raising=False)
    monkeypatch.setenv(env, KEY)                                  # a key in the environment is NOT a key source
    p = cls()
    assert not p.configured() and p.key() == ""
    net = Net().reply(ok("{}"))
    install(net)
    reg = R.Registry([p], resolver=R.SymbolResolver())
    lst = R.Listing("L", "gold" if cls is metalprice.MetalPrice else "ZZ", R.METAL if cls is metalprice.MetalPrice else R.EQUITY,
                    currency="USD")
    res = run(reg.latest(lst))
    assert res.status == "missing" and net.requests == []
    with pytest.raises(core.NotConfigured) as e:
        run(p.quote_latest(lst))
    assert KEY not in str(e.value) and env + "_FILE" in str(e.value)
    assert net.requests == []


@pytest.mark.parametrize("cls,env", KEYED)
def test_unreadable_or_empty_key_file_is_not_configured(cls, env, monkeypatch, tmp_path):
    monkeypatch.setenv(env + "_FILE", str(tmp_path / "nope"))
    assert not cls().configured()
    (tmp_path / "empty").write_text("\n")
    monkeypatch.setenv(env + "_FILE", str(tmp_path / "empty"))
    assert not cls().configured()


def test_wide_open_key_file_warns_without_the_key(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    monkeypatch.setenv("FINANCE_PRICE_ALPHAVANTAGE_KEY_FILE", key_file(tmp_path, mode=0o644))
    assert alphavantage.AlphaVantage().configured()
    assert "0600" in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("status,body", [(200, "garbage " + KEY), (500, KEY), (401, KEY), (429, KEY), (200, '{"Error Message": "%s"}' % KEY),
                                         (200, '{"success": false, "error": {"code": 999, "info": "%s"}}' % KEY), (200, '{"s": "error", "errmsg": "%s"}' % KEY)])
def test_the_key_never_appears_in_logs_results_or_exception_text(status, body, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    provs = []
    for cls, env in KEYED:
        monkeypatch.setenv(env + "_FILE", key_file(tmp_path, env.lower()))
        p = cls()
        p.open_hosts()
        provs.append(p)
    net = Net().reply(httpx.Response(status, text=body))
    h = install(net)
    reg = R.Registry(provs, resolver=R.SymbolResolver())
    texts = []
    for lst in (R.Listing("L", "ZZ", R.EQUITY, "XNAS", currency="USD"), R.Listing("G", "gold", R.METAL, currency="EUR")):
        for fn in (lambda p, l: p.quote_latest(l), lambda p, l: p.quote_range(l, D1, D2)):
            for p in provs:
                if lst.kind not in p.capabilities.kinds:
                    continue
                try:
                    run(fn(p, lst))
                except Exception as e:                                            # noqa: BLE001 - we inspect them all
                    texts.append(f"{type(e).__name__}: {e}")
        texts.append(repr(run(reg.latest(lst))))
        texts.append(repr(run(reg.range(lst, D1, D2))))
    assert texts and all(KEY not in t for t in texts)                    # results and exception text
    assert KEY not in caplog.text and all(KEY not in repr(s) for s in h.sent) and KEY not in repr(reg.status())
