# SPDX-License-Identifier: AGPL-3.0-only
"""Each provider parsed from a RECORDED answer (tests/fixtures/market), offline."""
import asyncio
from pathlib import Path

import pytest

from finance_agent.market import core, ecb, edgar, eurostat, finnhub, fred, justetf, openfigi, yahoo

FIX = Path(__file__).parent / "fixtures" / "market"


def run(c):
    return asyncio.run(c)


def test_yahoo_chart_recorded(market):
    c, prov = run(yahoo.chart("IWDA.AS", "1mo", "1d"))
    assert c["symbol"] == "IWDA.AS" and c["currency"] == "EUR" and c["type"] == "ETF"
    assert len(c["points"]) >= 15 and c["price"] > 0
    assert all(len(p) == 3 and p[0] < p[0] + "z" for p in c["points"])
    assert prov.provider.startswith("Yahoo") and prov.asof.startswith("20") and prov.kind == "delayed"
    prev = yahoo.previous_close(c)
    assert prev and prev == [p[1] for p in c["points"] if p[0] < c["market_time"][:10]][-1]


def test_yahoo_dividends_recorded(market):
    c, _ = run(yahoo.chart("KO", "2y", "1mo", events=True))
    assert len(c["dividends"]) >= 2 and c["dividends"][0][1] == pytest.approx(0.51)
    assert market.requests[0].url.params["events"] == "div,split"


def test_yahoo_not_found_and_bad_input(market):
    with pytest.raises(core.NotFound):
        run(yahoo.chart("NOSUCH1", "1mo", "1d"))
    with pytest.raises(core.MarketError):
        run(yahoo.chart("bad symbol!", "1mo", "1d"))
    with pytest.raises(core.MarketError):
        run(yahoo.chart("IWDA.AS", "42y", "1d"))


def test_yahoo_unreadable_answer(market, monkeypatch):
    market.http.cache.put(market.http._key("yahoo", "GET", yahoo.CHART + "ZZ",
                                           {"range": "1mo", "interval": "1d", "includeAdjustedClose": "true"}, None),
                          "<html>captcha</html>", 99, __import__("time").time())
    with pytest.raises(core.ProviderUnavailable, match="unreadable"):
        run(yahoo.chart("ZZ", "1mo", "1d"))


def test_yahoo_search_recorded(market):
    res, _ = run(yahoo.search("vwce", 5))
    assert res["quotes"][0]["symbol"] == "VWCE.DE" and res["quotes"][0]["type"] == "ETF"


def test_ecb_fx_and_cross(market):
    obs, prov = run(ecb.eur_rate("USD", 5))
    assert obs[-1] == ("2026-12-10", 1.0855) or obs[-1][0].startswith("2026-12")
    assert prov.provider == "ECB Data Portal" and prov.kind == "eod"
    assert run(ecb.eur_rate("EUR"))[0] == [("", 1.0)]
    cross, _ = run(ecb.cross("USD", "EUR", last=1))
    assert cross[-1][1] == pytest.approx(1 / obs[-1][1])
    with pytest.raises(core.MarketError):
        run(ecb.eur_rate("EURO"))


def test_ecb_yield_series_monthly(market):
    obs, prov = run(ecb.series("IRS/M.IT.L.L40.CI.0000.EUR.N.Z", 3))
    assert obs[-1] == ("2026-11", 4.497) and prov.kind == "monthly"


def test_eurostat_jsonstat_recorded(market):
    obs, prov = run(eurostat.series("inflation", "IT", 3))
    assert obs == [("2025-10", 1.3), ("2025-11", 1.1), ("2025-12", 1.2)] and prov.provider == "Eurostat"
    with pytest.raises(core.MarketError):
        run(eurostat.series("inflation", "XX"))
    with pytest.raises(core.MarketError):
        run(eurostat.series("nonsense", "IT"))


def test_justetf_parse_recorded():
    d = justetf.parse((FIX / "justetf_profile.html").read_text())
    assert d["name"].startswith("iShares Core MSCI World") and d["ter_pct"] == 0.20
    assert d["distribution"] == "Accumulating" and d["replication"] == "Physical" and d["domicile"] == "Ireland"
    assert len(d["top_holdings"]) == 10 and d["top_holdings"][0] == {"name": "Apple", "weight_pct": 5.62, "isin": "US0378331005"}
    assert d["n_holdings"] == 1247 and d["top10_weight_pct"] == 26.47
    assert d["countries"][0]["name"] == "United States" and d["sectors"][0]["name"] == "Technology"


def test_justetf_layout_change_degrades_cleanly(market):
    assert justetf.parse("<html><body>redesigned</body></html>") == {}
    with pytest.raises(core.NotFound, match="layout"):
        run(justetf.profile("US0378331005"))                  # fixture answers an empty page for other ISINs
    with pytest.raises(core.MarketError, match="check digit"):
        run(justetf.profile("IE00B4L5Y984"))


def test_justetf_switch_off(market, monkeypatch):
    monkeypatch.setenv("FINANCE_JUSTETF", "0")
    with pytest.raises(core.NotConfigured):
        run(justetf.profile("IE00B4L5Y983"))
    assert market.requests == []


def test_openfigi_recorded(market):
    rows, _ = run(openfigi.by_isin("IE00B4L5Y983"))
    assert rows[0]["ticker"] == "IWDA" and rows[0]["yahoo_symbol"] == "IWDA.AS"
    assert market.requests[0].method == "POST"
    assert b"IE00B4L5Y983" in market.requests[0].content and len(market.requests[0].content) < 100   # only the ISIN


def test_edgar_needs_a_contact_user_agent(market, monkeypatch):
    with pytest.raises(core.NotConfigured, match="FINANCE_SEC_USER_AGENT"):
        run(edgar.filings("AAPL"))
    monkeypatch.setenv("FINANCE_SEC_USER_AGENT", "no-contact-here")
    with pytest.raises(core.NotConfigured):
        run(edgar.filings("AAPL"))
    monkeypatch.setenv("FINANCE_SEC_USER_AGENT", "Example Org ops@example.org")
    assert run(edgar.filings("AAPL"))[0]["filings"] == []          # the 8-row fixture holds only forms 4/144
    d, prov = run(edgar.filings("AAPL", forms=("4",)))
    assert len(d["filings"]) == 6 and d["filings"][0]["form"] == "4"
    assert d["filings"][0]["url"].startswith("https://www.sec.gov/Archives/edgar/data/")
    assert all(r.headers["user-agent"] == "Example Org ops@example.org" for r in market.requests)


def test_fred_needs_key_and_skips_missing_values(market, monkeypatch):
    with pytest.raises(core.NotConfigured, match="FINANCE_FRED_KEY"):
        run(fred.observations("us_10y"))
    assert market.requests == []
    monkeypatch.setenv("FINANCE_FRED_KEY", "secret-key")
    obs, prov = run(fred.observations("us_10y", last=10))
    assert obs[-1] == ("2026-10-05", 4.5) and len(obs) == 5       # "." skipped
    assert market.keys["fred"] == "secret-key"
    with pytest.raises(core.MarketError):
        run(fred.observations("../../etc/passwd"))                # whitelist only


def test_finnhub_key_goes_in_a_header_not_the_url(market, monkeypatch):
    with pytest.raises(core.NotConfigured):
        run(finnhub.earnings_calendar("2026-10-12", "2026-11-12"))
    monkeypatch.setenv("FINANCE_FINNHUB_KEY", "fh-key")
    rows, _ = run(finnhub.earnings_calendar("2026-10-12", "2026-11-12"))
    assert rows[0]["symbol"] == "TECH" and market.keys["finnhub"] == "fh-key"
    assert all("fh-key" not in str(r.url) for r in market.requests)
    news, _ = run(finnhub.company_news("TECH", "2026-10-01", "2026-10-12"))
    assert news[0]["title"] == "TECH beats estimates" and news[0]["date"].startswith("20")
