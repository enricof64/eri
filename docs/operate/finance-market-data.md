# ERI Finance: market data, advisory tools and what leaves your server

ERI Finance (`finance-agent`) reads your own money from Wealthfolio and your bank
feed. The market layer adds what those cannot know: prices, ETF costs and
holdings, rates, inflation, and analytics that put your real positions against
history. Code: `integrations/wealthfolio/server/finance_agent/market/`. Contract:
SPEC §870.

## Tools (all read-only)

| Tool (`oapi__finance__…`) | Needs your Wealthfolio | Source |
|---|---|---|
| `quote`, `price_history`, `search_instrument` | no | Yahoo Finance |
| `instrument_profile`, `compare_instruments` | no | Yahoo + justETF (ISIN) + OpenFIGI |
| `fx_rate`, `rates_snapshot` | no | ECB Data Portal (FRED for US rates) |
| `macro_series` | no | Eurostat (FRED for US) |
| `tax_wrapper_info` | no | static reviewed file, no network |
| `recent_filings` | no | SEC EDGAR |
| `monte_carlo_goal` | optional (starting capital) | computed here (history from Yahoo if asked) |
| `risk_metrics`, `portfolio_stress`, `benchmark_comparison` | yes | your positions + Yahoo prices |
| `dividend_calendar`, `earnings_calendar`, `news_for_holdings` | yes | Yahoo, Finnhub |

`simula_ribilanciamento` also takes fees and a tax rate now (`commissione_pct`, `commissione_fissa`,
`quota_plusvalenza_pct`, `aliquota_pct`; all default 0 = old behaviour).

## Providers: what was verified, 2026-12-11, from the host and from inside the container

| Provider | Key | State | Notes |
|---|---|---|---|
| Yahoo Finance `v8/finance/chart`, `v1/finance/search` | none | works | Unofficial; can change or block at any time. `quoteSummary` needs a cookie+crumb and answers 401: not used |
| ECB Data Portal (FX, key rates, Euribor, ESTR, AAA yield curve, country 10y yields, HICP) | none | works | Official. 10y country yields are monthly averages |
| Eurostat (HICP, unemployment, GDP) | none | works | Official, lags weeks; euro area is `EA21` since 2026 (the code tries EA21, EA20, EA) |
| justETF public page | none | works | HTML scraping through `data-testid` attributes; fragile; disable with `FINANCE_JUSTETF=0` |
| OpenFIGI | none | works | 25 requests/minute |
| SEC EDGAR | none, but a contact User-Agent | `data.sec.gov` works; `www.sec.gov` rate-limits generic agents | Set `FINANCE_SEC_USER_AGENT="Your Name you@example.org"` |
| FRED | free key | not verified with a key (none available); the key-less CSV timed out | Activates when `FINANCE_FRED_KEY` is set |
| Finnhub | free key | not verified with a key | News and earnings calendar; Yahoo news is the keyless fallback for news |
| Stooq | none | DROPPED: CSV now sits behind a JavaScript check | |
| Alpha Vantage, Financial Modeling Prep | free key | NOT implemented | Finnhub covers the same ground; the layer takes a new provider as one small module |
| Banca d'Italia, ISTAT | none | NOT used | No clean keyless API found; ECB and Eurostat give BTP yields and inflation |

Where to create the free keys (no card): FRED <https://fredaccount.stlouisfed.org/apikeys>, Finnhub
<https://finnhub.io/register>. EDGAR needs no account.

## Privacy: what leaves the process

Only instrument identifiers (tickers, ISINs), currency codes, public series ids and date ranges.
Never an amount, a quantity, an account name, a person. Weights, euro figures and VaR amounts are
computed inside finance-agent after the data came back. Two honest caveats: the **set of tickers you
hold** is visible to Yahoo when you ask for risk, stress, dividends or news (unavoidable: it is how the
price is requested); `earnings_calendar` fetches the whole market's calendar and matches locally, so
it sends no ticker. Answers are cached (quote 1 min, daily history 1 h, profiles 7 days), so repeated
questions do not repeat requests. A test fails if a request carries a Wealthfolio amount or name.

## Network and secrets (host changes: not applied by the PR)

1. **Outbound access**: nothing to change. `finance-agent` sits on a shared bridge network that is not
   `internal`, and a request from inside the container to Yahoo, ECB, Eurostat, justETF, OpenFIGI and
   EDGAR returned 200 on 2026-12-11. In the process, `ALLOWED_HOSTS` (`market/core.py`) refuses any
   other host, so a bug cannot send data elsewhere; if you also want a network-level allow-list, put
   an egress proxy in front and set `HTTPS_PROXY` for the container (httpx honours it); the hosts are
   `query1.finance.yahoo.com`, `query2.finance.yahoo.com`, `data-api.ecb.europa.eu`, `ec.europa.eu`,
   `www.justetf.com`, `api.openfigi.com`, `data.sec.gov`, `www.sec.gov`, `api.stlouisfed.org`, `finnhub.io`.
2. **Image**: deploy the `finance-agent` image built from this PR (it contains the new module).
3. **Keys (optional)**, in the folder you already mount for the other finance secrets (mode 0600, readable by the
   container user), one value per file, then in the `finance-agent` service of your compose project:

```yaml
    environment:
      FINANCE_FRED_KEY_FILE: /run/secrets/finance/fred_key
      FINANCE_FINNHUB_KEY_FILE: /run/secrets/finance/finnhub_key
      FINANCE_SEC_USER_AGENT_FILE: /run/secrets/finance/sec_user_agent
      FINANCE_MARKET_CACHE: /cache/market.sqlite      # optional: survive restarts
    volumes:
      - /path/to/finance-agent/cache:/cache # optional, writable by the container user
    mem_limit: 384m                                   # headroom for large simulations
```

   Without a key the tool answers «NOT CONFIGURED … do not retry» and the agent falls back to `web_search`.
4. The finance tools are «sensitive» for model routing (SPEC §73.9): on a cloud model they are refused
   unless the install allows cloud models for private data. The market-only tools share that rule.

## Risks

- Yahoo and justETF are unofficial/scraped: they can break or block without notice; the parsers return
  less (never invented data) and the tool says so. Check their terms of use before running this on a public install.
- ETF TER and holdings from justETF are for analysis: the KID is the reference.
- Historical VaR, stress and Monte Carlo are models of the past; the tool texts say so.
- `tax_wrapper_info` was drafted by an AI from official sources and is NOT yet reviewed by a tax
  professional; entries flagged `verify` change often. Review `data/tax_wrappers.json` and bump `last_reviewed`.
