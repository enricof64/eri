## 870. ERI Finance market data and advisory tools (2026-12-11, branch `feat/finance-market-data`)

ERI Finance (§ finance-agent, preset `eri-finance`) only knew the person's own data (Wealthfolio, bank feed). To advise it also needs
the market: prices, what an ETF costs and holds, rates, inflation, and the person's real positions measured against history. This
section adds that to the **finance-agent service**, without changing who may call it or the one write (`registra_operazione`).

### 870.1 Contract

- **Provider layer** (`finance_agent/market/core.py`): every external request goes through one client with a host allow-list, a sqlite cache
  with a TTL per kind of data, a minimum interval per provider, a timeout, retry with back-off on 429/5xx, and, when the provider is down,
  the last cached answer marked STALE (never older than 7 days). Every result carries a **provenance line** (provider, as-of, delayed/EOD/
  monthly/static, cached/stale). A provider with a missing key raises «not configured»: the route answers 200 with `NOT CONFIGURED ... do
  not retry`, not an error.
- **Privacy**: only tickers, ISINs, currency codes, public series ids and date ranges leave the process. Weights, euro amounts and VaR
  amounts are computed after the answer returns. `earnings_calendar` fetches the whole calendar and matches locally. A test asserts on the
  requests of a fake transport that no Wealthfolio amount, account name or identity header is ever sent.
- **Providers**: Yahoo chart/search (unofficial), ECB (FX, key rates, Euribor, ESTR, AAA curve, country 10y yields, HICP), Eurostat
  (HICP, unemployment, GDP), justETF public page (TER, distribution, replication, domicile, top holdings, countries, sectors; scraped,
  switch `FINANCE_JUSTETF=0`), OpenFIGI (ISIN to listings); with a key: FRED, Finnhub; EDGAR needs `FINANCE_SEC_USER_AGENT`. Stooq was
  dropped (JavaScript wall). Verified table and where to create the keys: docs/operate/finance-market-data.md.
- **Tools** (read-only GET, English descriptions, strict validation, outputs clipped to 3800 chars): `quote`, `price_history`,
  `search_instrument`, `instrument_profile`, `compare_instruments`, `fx_rate`, `rates_snapshot`, `macro_series`, `tax_wrapper_info`,
  `recent_filings`, `monte_carlo_goal` (work without Wealthfolio) and `risk_metrics`, `portfolio_stress`, `benchmark_comparison`,
  `dividend_calendar`, `earnings_calendar`, `news_for_holdings` (need the caller's Wealthfolio, `x-second-brain` connector required).
  `simula_ribilanciamento` gains optional fees and a tax rate (defaults 0 = the old answer).
- **Analytics** (`market/analytics.py`, pure Python, no numpy): constant-weight portfolio of the largest holdings that have a ticker and
  price data (the share covered is printed), prices converted to `FINANCE_BASE_CURRENCY` with daily FX; volatility, max drawdown,
  Sharpe/Sortino against ESTR, beta and correlation, historical VaR/CVaR (1 day and 21 days), risk contribution; stress windows
  2008-09-12..2009-03-09, 2011-04-29..2011-10-03, 2020-02-19..2020-03-23, 2022-01-03..2022-10-12 on weekly prices (a holding that did not
  exist then takes a total-return stand-in of its OWN asset class and is listed with it: equity, bond, real estate, commodity, crypto; money
  market is assumed unchanged; a holding with no class, or whose class has no stand-in covering the window, is shown as "not stressed (no
  proxy)" and left out of the result, never given an equity number) and an equity-fall x rate-rise grid by Wealthfolio asset class (bond duration is an
  assumption, default 6); Monte Carlo with lognormal monthly returns, goal in today's money, seeded (default 42). `expected_return` is the ARITHMETIC mean
  and the simulation subtracts the volatility drag itself; when it is estimated from a price history, the compound growth (CAGR) is converted
  with `(1+cagr)*exp(sigma^2/2)-1` so that the simulated median grows at the historical CAGR, and the answer prints both figures.
- **External text** (news, headlines) is labelled untrusted, stripped of control characters and clipped.
- **Tax wrappers**: `data/tax_wrappers.json` (Italy, France) is static, versioned, with source links and `last_reviewed`; entries that move
  often carry `verify: true` and the tool says so. It is drafted by an AI and must be reviewed by a tax professional (docs/operate/finance-market-data.md).

### 870.2 Agent

The preset instructions are an advisor playbook (goal/horizon/risk first, costs, wrapper, diversification and overlap, currency, emergency
fund, concentration, sequence risk, rebalancing; facts/analysis/opinion separated; one line when something is a forecast; no boilerplate).
The tool list is unchanged: `oapi__finance__*` picks up the new operations. `registra_operazione` keeps the single-approval flow.

### 870.3 Files

`integrations/portfolio-tracker/server/finance_agent/market/{core,yahoo,ecb,eurostat,fred,finnhub,edgar,justetf,openfigi,analytics,service,api,text}.py`,
`.../market/data/tax_wrappers.json`, tests `tests/test_market_*.py` with recorded fixtures in `tests/fixtures/market/`.
