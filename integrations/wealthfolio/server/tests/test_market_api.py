# SPDX-License-Identifier: AGPL-3.0-only
"""The market and advisory tools through the HTTP API, offline."""
import json
import re

import pytest
from conftest import ALICE, BOB

from finance_agent import app as appmod

MARKET_ONLY = {"quote", "price_history", "instrument_profile", "search_instrument", "compare_instruments", "fx_rate",
               "rates_snapshot", "macro_series", "tax_wrapper_info", "recent_filings", "monte_carlo_goal"}
PORTFOLIO = {"risk_metrics", "portfolio_stress", "benchmark_comparison", "dividend_calendar", "earnings_calendar",
             "news_for_holdings"}


def ops():
    doc = appmod.lean_openapi()
    return {op["operationId"]: (m, op, p) for p, item in doc["paths"].items() for m, op in item.items()}


def test_new_tools_are_read_only_and_connector_scoped():
    o = ops()
    for name in MARKET_ONLY | PORTFOLIO:
        m, op, _ = o[name]
        assert m == "get", name                                   # nothing new writes
        assert len(op["summary"]) <= 480, name                    # ERI caps tool descriptions
        assert (op.get("x-second-brain") == {"connector": "optional"}) == (name in MARKET_ONLY), name
    assert {k for k, (m, *_r) in o.items() if m == "post"} == {"registra_operazione", "aggiorna_prezzo_manuale", "modifica_operazione",
                                                                                    "elimina_operazione", "imposta_fonte_prezzo", "riclassifica_trasferimento"}


def test_every_market_tool_needs_a_person(client):
    for path in ("/market/quote?symbol=AAPL", "/portfolio/risk", "/market/rates"):
        assert client.get(path, headers={"X-Brain-User": ""}).status_code == 401


# ── market-only tools ────────────────────────────────────────────────────────

def test_quote(client, market):
    r = client.get("/market/quote?symbol=IWDA.AS")
    assert r.status_code == 200, r.text
    assert "IWDA.AS" in r.text and "EUR" in r.text and "Source: Yahoo Finance" in r.text and "as of 20" in r.text
    assert "vs previous close" in r.text


def test_quote_validation_and_unknown(client, market):
    assert client.get("/market/quote?symbol=x").status_code == 422
    assert client.get("/market/quote?symbol=bad%20sym!!").status_code == 400
    assert client.get("/market/quote?symbol=IE00B4L5Y984").status_code == 400            # wrong check digit
    r = client.get("/market/quote?symbol=NOSUCH1")
    assert r.status_code == 404 and "NOSUCH1" in r.json()["detail"]


def test_quote_by_isin_resolves_via_search(client, market):
    r = client.get("/market/quote?symbol=IE00B4L5Y983")
    assert r.status_code == 200 and "resolved to" in r.text
    assert any(str(q.url).startswith("https://query2.finance.yahoo.com/v1/finance/search") for q in market.requests)


def test_provider_down_gives_502_not_a_crash(client, market):
    market.down.add("query1.finance.yahoo.com")
    r = client.get("/market/quote?symbol=ZZTOP")
    assert r.status_code == 502 and "unreachable" in r.json()["detail"]


def test_price_history_with_benchmark(client, market):
    r = client.get("/market/history?symbol=WRLD&range=2y&interval=1wk&benchmark=%5EGSPC")
    assert r.status_code == 200, r.text
    assert "Max drawdown" in r.text and "Volatility" in r.text and "Benchmark ^GSPC" in r.text and "correlation" in r.text
    assert client.get("/market/history?symbol=WRLD&range=7y").status_code == 400
    assert client.get("/market/history?symbol=WRLD&interval=1h").status_code == 400


def test_instrument_profile_etf_by_isin_and_without(client, market):
    r = client.get("/market/profile?identifier=IE00B4L5Y983")
    assert "TER 0.20%" in r.text and "Accumulating" in r.text and "Apple" in r.text and "justETF" in r.text
    r = client.get("/market/profile?identifier=WRLD")
    assert r.status_code == 200 and "needs the ISIN" in r.text
    market.down.add("www.justetf.com")
    market.http.cache.prune(1e12)                                  # drop what the first call cached
    market.http.cache._db.execute("DELETE FROM kv"); market.http.cache._db.commit()
    r = client.get("/market/profile?identifier=IE00B4L5Y983")
    assert r.status_code == 200 and "Price " in r.text and "ETF data unavailable" in r.text   # price part survives


def test_search_instrument(client, market):
    r = client.get("/market/search?query=vwce")
    assert "VWCE.DE" in r.text and "Vanguard FTSE All-World" in r.text
    r = client.get("/market/search?query=IE00B4L5Y983")
    assert "OpenFIGI listings" in r.text and "IWDA.AS" in r.text


def test_compare_instruments(client, market):
    r = client.get("/market/compare?identifiers=WRLD,LUX&range=2y")
    assert r.status_code == 200, r.text
    assert "Correlation" in r.text and "Max drawdown" in r.text and "WRLD" in r.text
    assert client.get("/market/compare?identifiers=WRLD").status_code == 400
    assert client.get("/market/compare?identifiers=A1,B1,C1,D1,E1,F1").status_code == 400


def test_fx_and_rates(client, market):
    r = client.get("/market/fx?base=EUR&quote=USD")
    assert "1 EUR = 1.0855 USD" in r.text and "ECB" in r.text
    r = client.get("/market/fx?base=GBP&quote=CHF&history_days=7")
    assert r.status_code == 200 and "1 GBP =" in r.text
    assert client.get("/market/fx?base=EU&quote=USD").status_code == 422
    r = client.get("/market/rates")
    assert "ECB deposit facility" in r.text and "BTP-Bund" in r.text and "not configured" in r.text


def test_rates_survive_one_series_failing(client, market):
    market.down.add("data-api.ecb.europa.eu")
    r = client.get("/market/rates")
    assert r.status_code == 200 and "n/a" in r.text


def test_macro_series_and_not_configured_paths(client, market, monkeypatch):
    r = client.get("/market/macro?indicator=inflation&country=IT&points=3")
    assert "2025-12" in r.text and "Eurostat" in r.text
    r = client.get("/market/macro?indicator=us_10y")
    assert r.status_code == 200 and r.text.startswith("NOT CONFIGURED") and "FINANCE_FRED_KEY" in r.text
    r = client.get("/market/filings?ticker=AAPL")
    assert r.text.startswith("NOT CONFIGURED") and "FINANCE_SEC_USER_AGENT" in r.text
    monkeypatch.setenv("FINANCE_FRED_KEY", "k")
    r = client.get("/market/macro?indicator=us_10y")
    assert "DGS10" not in r.text and "4.5" in r.text
    assert market.keys["fred"] == "k"
    assert client.get("/market/macro?indicator=bogus&country=IT").status_code == 400
    assert client.get("/market/macro?indicator=inflation&country=ZZ").status_code == 400


def test_tax_wrapper_info_static(client, market):
    r = client.get("/market/tax-wrappers?country=FR")
    assert "pea" in r.text and "pfu" in r.text and market.requests == []        # static: no network at all
    r = client.get("/market/tax-wrappers?country=IT&topic=etf_losses_rule")
    assert "redditi di capitale" in r.text and "reviewed 2026-12-11" in r.text and "not advice" in r.text
    r = client.get("/market/tax-wrappers?country=FR&topic=pea")
    assert "150,000" in r.text and "225,000" in r.text and "VERIFY" in r.text and "service-public.gouv.fr" in r.text
    assert "31.4%" in client.get("/market/tax-wrappers?country=FR&topic=pfu").text
    assert client.get("/market/tax-wrappers?country=DE").status_code == 400
    assert client.get("/market/tax-wrappers?country=IT&topic=nope").status_code == 400


def test_tax_data_file_is_wellformed():
    from finance_agent.market import api
    d = json.loads((api.DATA / "tax_wrappers.json").read_text())
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", d["last_reviewed"]) and d["schema_version"] == 1
    for code, c in d["countries"].items():
        assert c["sources"] and all(s["url"].startswith("https://") for s in c["sources"]), code
        for key, t in c["topics"].items():
            assert t["summary"] and isinstance(t["verify"], bool), (code, key)


def test_monte_carlo_goal(client, market):
    r = client.get("/scenari/monte-carlo?goal=100000&years=20&monthly=300&expected_return=6&volatility=15&initial=10000&paths=1000")
    assert r.status_code == 200, r.text
    assert "Probability of reaching 100,000 EUR" in r.text and "Taxes are NOT included" in r.text and "seed 42" in r.text
    again = client.get("/scenari/monte-carlo?goal=100000&years=20&monthly=300&expected_return=6&volatility=15&initial=10000&paths=1000")
    assert again.text == r.text                                                     # reproducible
    d = client.get("/scenari/monte-carlo?goal=1000&years=5&initial=0&paths=500")
    assert "DEFAULT generic assumptions" in d.text
    h = client.get("/scenari/monte-carlo?goal=50000&years=10&monthly=100&initial=0&history_symbol=WRLD&paths=500")
    assert "PAST performance" in h.text
    assert market.requests and all(q.url.host != "wealthfolio.test" for q in market.requests)
    assert client.get("/scenari/monte-carlo?goal=0&years=5").status_code == 422
    assert client.get("/scenari/monte-carlo?goal=10&years=61").status_code == 422
    assert client.get("/scenari/monte-carlo?goal=10&years=5&paths=10").status_code == 422


def test_monte_carlo_uses_wealthfolio_value_when_connected(client, market, fake):
    r = client.get("/scenari/monte-carlo?goal=50000&years=10&expected_return=5&volatility=10&paths=500")
    assert "start 20,000" in r.text                                                 # invested value from the fake WF
    r = client.get("/scenari/monte-carlo?goal=50000&years=10&expected_return=5&volatility=10&paths=500", headers=BOB)
    assert "start 0" in r.text                                                      # no connector: still works


# ── portfolio tools ──────────────────────────────────────────────────────────

def test_risk_metrics(client, market):
    r = client.get("/portfolio/risk?period=3y")
    assert r.status_code == 200, r.text
    for w in ("Volatility", "Max drawdown", "Sharpe", "Sortino", "Beta vs IWDA.AS", "VaR 95% 1-day", "CVaR 95% 1-month",
              "Risk contribution", "Correlation of daily returns"):
        assert w in r.text, w
    assert "WRLD" in r.text and "LUX" in r.text and "TECH" in r.text
    assert "USD->EUR converted" in r.text                       # TECH trades in USD
    assert client.get("/portfolio/risk?period=9y").status_code == 400
    assert client.get("/portfolio/risk?benchmark=bad%20sym").status_code == 400


def test_risk_metrics_reports_holdings_without_data(client, market, fake):
    fake.holdings.append({"id": "h9", "accountId": "a-cto", "holdingType": "security", "quantity": 1,
                          "instrument": {"symbol": "NOSUCH9", "name": "Gone", "currency": "EUR"},
                          "marketValue": {"local": 500.0, "base": 500.0}, "costBasis": {"local": 400.0, "base": 400.0},
                          "asOfDate": "2026-07-10", "localCurrency": "EUR"})
    r = client.get("/portfolio/risk?period=1y")
    assert r.status_code == 200 and "NOSUCH9: no data" in r.text


def test_portfolio_stress(client, market):
    r = client.get("/portfolio/stress")
    assert r.status_code == 200, r.text
    for s in ("2008 global financial crisis", "2020 covid crash", "2022 rates shock", "Equity shock"):
        assert s in r.text, s
    rows = {m.group(1): float(m.group(2)) for m in re.finditer(r"\| (2020 covid crash|2008 global financial crisis) \|[^|]*\| ([-+][\d.]+)%", r.text)}
    assert rows and all(-35 < v < -10 for v in rows.values()), rows            # the synthetic series dips ~30% mid-window
    assert "Instant shock grid" in r.text


def test_benchmark_comparison(client, market):
    r = client.get("/portfolio/benchmark?benchmark=IWDA.AS=70,AGGH.MI=30")
    assert r.status_code == 200, r.text
    assert "IWDA.AS 70%" in r.text and "Tracking error" in r.text and "| 1y |" in r.text and "backtest of the CURRENT mix" in r.text
    assert client.get("/portfolio/benchmark?benchmark=A=x").status_code == 400
    assert client.get("/portfolio/benchmark?benchmark=A=-1").status_code == 400


def test_dividend_calendar_estimates(client, market):
    r = client.get("/portfolio/dividends")
    assert r.status_code == 200, r.text
    assert "TECH" in r.text and "ESTIMATES" in r.text and "No dividends (accumulating or non-paying)" in r.text
    assert re.search(r"\| TECH \| \d+/yr \|", r.text)


def test_earnings_calendar_needs_key_and_matches_locally(client, market, monkeypatch):
    r = client.get("/portfolio/earnings")
    assert r.text.startswith("NOT CONFIGURED") and "FINANCE_FINNHUB_KEY" in r.text
    monkeypatch.setenv("FINANCE_FINNHUB_KEY", "fhk")
    r = client.get("/portfolio/earnings?days=30")
    assert "TECH" in r.text and "OTHER" not in r.text and "2026-10-20" in r.text
    fin = [q for q in market.requests if q.url.host == "finnhub.io"]
    assert fin and all("symbol" not in dict(q.url.params) for q in fin)          # the whole calendar: no holding sent


def test_news_is_labelled_untrusted_and_clipped(client, market):
    r = client.get("/portfolio/news?top=3&per_symbol=2")
    assert r.status_code == 200
    assert r.text.startswith("EXTERNAL TEXT") and "untrusted" in r.text
    assert "\x00" not in r.text and len(r.text) <= 3800


def test_portfolio_tools_need_the_wealthfolio_connector(client, market):
    for path in ("/portfolio/risk", "/portfolio/stress", "/portfolio/benchmark", "/portfolio/dividends",
                 "/portfolio/earnings", "/portfolio/news"):
        r = client.get(path, headers=BOB)
        assert r.status_code == 401 and "Wealthfolio non collegato" in r.json()["detail"], path
    assert market.requests == []


# ── PRIVACY: what actually left the process ──────────────────────────────────

def test_no_personal_data_in_any_outgoing_request(client, market, monkeypatch):
    monkeypatch.setenv("FINANCE_FINNHUB_KEY", "fhk")
    for path in ("/portfolio/risk?period=3y", "/portfolio/stress", "/portfolio/benchmark", "/portfolio/dividends",
                 "/portfolio/earnings", "/portfolio/news", "/market/quote?symbol=WRLD",
                 "/scenari/monte-carlo?goal=777001&years=10&monthly=654321&initial=123457&expected_return=6&volatility=15&paths=500",
                 "/market/compare?identifiers=WRLD,LUX&range=2y"):
        assert client.get(path).status_code == 200, path
    assert market.requests
    tokens = ("12000", "6000", "2000", "18000", "20000", "229000", "777001", "654321", "123457", "broker", "pea", "alice",
              "pw-alice", "wf_session", "wealthfolio", "x-brain", "conto", "authorization")
    for req in market.requests:
        assert req.url.host in {"query1.finance.yahoo.com", "query2.finance.yahoo.com", "data-api.ecb.europa.eu",
                                "finnhub.io", "ec.europa.eu", "www.justetf.com", "api.openfigi.com"}
        blob = (str(req.url) + " " + req.content.decode("utf-8", "ignore") + " " +
                " ".join(f"{k}:{v}" for k, v in req.headers.items())).lower()
        for t in tokens:
            assert not re.search(r"(?<![\w.-])" + re.escape(t) + r"(?![\w])", blob), (t, blob[:200])
        if req.url.host == "finnhub.io":
            assert req.headers["x-finnhub-token"] == "fhk"
