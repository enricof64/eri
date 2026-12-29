# ERI Finance: market data, advisory tools and what leaves your server

ERI Finance (`finance-agent`) reads your own money from Wealthfolio and your bank
feed. The market layer adds what those cannot know: prices, ETF costs and
holdings, rates, inflation, and analytics that put your real positions against
history. Code: `integrations/portfolio-tracker/server/finance_agent/market/`. Contract:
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
| Alpha Vantage | free key | opt-in adapter in the registry (see below), not verified with a key | Daily closes, FX |
| Financial Modeling Prep | free key | NOT implemented | |
| Banca d'Italia, ISTAT | none | NOT used | No clean keyless API found; ECB and Eurostat give BTP yields and inflation |

Where to create the free keys (no card): FRED <https://fredaccount.stlouisfed.org/apikeys>, Finnhub
<https://finnhub.io/register>. EDGAR needs no account.

## Provider registry and opt-in providers (SPEC §942.5.1, off by default)

`market/registry.py` puts one registry in front of the price providers: priority, a preferred provider per kind
and per instrument, a symbol map per provider (`market/data/exchange_map.json`, extend it with
`FINANCE_MARKET_EXCHANGE_MAP_FILE`), a circuit breaker (three failures in a row park a provider for six hours,
then one probe), a 429 block of six hours, a daily call cap per provider and a cache. Nothing calls it by default:
the native portfolio engine (`FINANCE_PORTFOLIO_ENABLED`, which needs `FINANCE_NATIVE_ENABLED`) is the consumer.
**Yahoo stays the free default and needs no key.** Every other provider is opt-in with your own key in a host file
(mode 0600, one value per file, `FINANCE_PRICE_<ID>_KEY_FILE`; a key in an environment value is ignored; no shared
or bundled key exists). Without the file the provider is never called.

| Provider (id) | Covers | Opt-in | Free tier (from the provider's documentation on 2026-12-15) | ERI default cap | Caveat |
|---|---|---|---|---|---|
| Yahoo (`yahoo`) | equities, ETFs, funds, FX, crypto | none | none stated (unofficial) | 300/day | Unofficial, can change or block |
| Finnhub (`finnhub`) | US equities, latest only | `FINANCE_FINNHUB_KEY_FILE` | 60 calls/min | 300/day | Candles are not in the free plan |
| Alpha Vantage (`alphavantage`) | global equities, ETFs, FX | `FINANCE_PRICE_ALPHAVANTAGE_KEY_FILE` | 25 requests/day | 20/day | Key travels as a query parameter (masked in logs); `outputsize=full` and adjusted series are premium |
| MarketData.app (`marketdata`) | US equities, ETFs | `FINANCE_PRICE_MARKETDATA_KEY_FILE` | 100 credits/day (reset 9:30 ET), 1 credit per candles answer | 80/day | Delayed data on the free plan; raw closes are requested |
| Metal Price API (`metalprice`) | gold, silver, platinum, palladium; the Beni `precious_metal` valuation | `FINANCE_PRICE_METALPRICE_KEY_FILE` (`FINANCE_PRICE_METALPRICE_EU=1` for the EU host) | home page: 100 requests/month; docs page states none | 3/day, 60/month | Non-commercial, attribution required on the free plan; `timeframe` may not be in the free plan (not verified) |
| US Treasury (`ustreasury`) | par yield curve; derived bond prices | `FINANCE_PRICE_USTREASURY_ENABLED=1` | no limit stated | 10/day | Bond prices are **derived** from the par yield (formula in the module), never a quote |
| Boerse Frankfurt (`boerse_frankfurt`) | XETR/XFRA listings by ISIN | history: `FINANCE_PRICE_BOERSE_FRANKFURT_URL` (https template with `{isin}`, `{mic}`, `{from}`, `{to}`); **latest price**: `FINANCE_PRICE_BOERSE_FRANKFURT_LATEST_URL` (`{isin}`, `{mic}`; see «Latest prices, accumulated daily») | no public documentation found | 50/day (both modes share it) | No URL in code or defaults: you add the one whose terms you checked (see the line below); never in a public default |
| Your own source (`custom_<name>`) | anything you describe | `FINANCE_PRICE_CUSTOM_CONFIG_FILE` and `FINANCE_PRICE_CUSTOM_ALLOWED_HOSTS` | yours | 50/day | Only hosts you list are reachable; asked only for instruments you assign to it |

The cap of any provider is overridable with `FINANCE_PRICE_<ID>_MAX_CALLS_DAY`; `FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY`
(default 300) is the ceiling. The call ledger stores counts, days and statuses, never a URL, a symbol or a key. If the
ledger cannot be read, no provider is called. A provider's host joins `ALLOWED_HOSTS` only when you have switched that
provider on. Check each provider's terms before a public installation; none of them was called while this was built
(all tests run on invented fixtures over a mocked transport), so every endpoint shape marked «not verified» in the module
docstrings still needs one real check by you.

Your own source: a JSON file names the sources, each with a URL template (`{symbol}`, `{from}`, `{to}`, https, a literal host
that you also list in `FINANCE_PRICE_CUSTOM_ALLOWED_HOSTS`), a format (CSV or JSON), the date and close fields, the date format,
the decimal separator, the currency and an optional header whose value is read from a key file. The same mapping reads a
local CSV file (quote import: rows are `manual` or `derived`).

## Latest prices, accumulated daily (bonds and funds Yahoo does not cover; SPEC §942.5, off by default)

**Why.** The native portfolio must value what it holds without Wealthfolio. Yahoo does not cover some euro bonds and
money-market funds, and the Boerse Frankfurt *history* endpoint answers an empty object to a plain request, so those
instruments have no price (`instruments_without_price` in the recompute output). The same website family has a *latest
price* endpoint that answers one JSON object (`lastPrice`, `timestampLastPrice`, `currency.originalValue`,
`tradedInPercent`, day high and low). It has no history, so the native store **builds the history by accumulating one
latest quote a day**.

**Honest status.** The endpoint is public and keyless but **undocumented**: no published terms for programmatic use, and it
can change or block at any time. **No URL is in the code or in any default**: the installer who adds the line below
accepts the terms (this page is the only place the endpoint is written out; the Wealthfolio custom providers already name the same host). Nothing was called while this was
built; every test uses an invented fixture over a mocked transport. The shape above is what Wealthfolio's custom
providers `bf-isin` and `bf-isin-frac` (`integrations/portfolio-tracker/providers/`) read on the owner's server, and that is the
only verification there is.

**Switch it on** (host change, not applied by any PR). In the `finance-agent` environment, next to the other
`FINANCE_PRICE_*` lines:

```
FINANCE_PRICE_BOERSE_FRANKFURT_LATEST_URL=https://api.boerse-frankfurt.de/v1/data/price_information/single?isin={isin}&mic={mic}
```

Only `{isin}` and `{mic}` are allowed, the host must be literal and https, and it joins the market allow-list only
because this variable is set. Optional: `FINANCE_PRICE_BOERSE_FRANKFURT_MAX_CALLS_DAY` (default 50). The instrument's venue must be empty, `XETR` or `XFRA` (a bond imported with another venue is not asked: `sync --dry-run` shows which instruments get a `plan latest` line). Recreate the container
and nothing else changes: with the variable unset the sync behaves exactly as before.

**What the sync then does** (every `sync` run, `PriceSync.run`). For each instrument that is still held, is not
`quote_mode = manual`, has no *provider* close in the last 7 days (manual and CSV-imported rows do not count, so you can backfill first; a manual quote for today itself does) and has an ISIN (its ticker may be the ISIN) on XETR/XFRA (or no venue), it
asks the endpoint once (venue `XFRA` when the listing names none) and stores the answer as **that exchange-local day's
close** (the timestamp is converted to Europe/Berlin, so 23:30 UTC is the next German day):

- kind `derived`, source `boerse_frankfurt_latest`: **never an official close**, and an official or manual close of the
  same day always wins (the price table keeps them as separate rows, and the engine ranks manual, then provider, then derived);
- one row per listing and day: a second run the same day refreshes that row, the next day adds one, an old row is never touched;
- a day that already has a manual or provider close is not written at all (outcome `skipped`);
- the carried-forward and stale rules of the engine are unchanged: a weekend carries Friday's row.

Run it **after the German close** (the Frankfurt floor trades until 20:00; for example 20:15) because the last poll of the day
becomes that day's close. A 401/403 parks the adapter for six hours; an answer of another shape is a malformed answer that counts
for the breaker (three in a row park it). Only the ISIN and the venue code leave the server.

**The unit is a per-instrument setting.** The endpoint quotes bonds in percent of nominal. Whether `86.125` means 86.125 EUR
per unit or 0.86125 per EUR of nominal depends on how *you* hold the position, so it is `instrument.quote_scale` (default 1,
as quoted). The stored row is the raw quote; the scale is applied when prices are read, to `*_latest` rows only (manual,
provider and CSV rows are never scaled), so fixing a wrong scale needs no data repair:

```
# a bond held as EUR nominal (1 unit = 1 EUR face, price as a fraction): percent -> fraction
python -m finance_agent.native.portfolio.cli instrument scale --person NAME --instrument ID --value percent
# a fund or an ETF, or a bond held in units priced in percent: as quoted (the default)
python -m finance_agent.native.portfolio.cli instrument scale --person NAME --instrument ID --value raw
python -m finance_agent.native.portfolio.cli recompute --person NAME
```

A wrong choice is a 100x error, so check the first valuation against a figure you know (same rule as `bf-isin` and
`bf-isin-frac` in Wealthfolio). Migration: `native/schema_portfolio_scale.sql` adds `quote_scale numeric(20,8) NOT NULL
DEFAULT 1` to `finance.instrument` (idempotent, applied with the portfolio schema); rollback `schema_portfolio_scale_rollback.sql`
(roll the code back first). Preview what a run would ask, without a call:
`python -m finance_agent.native.portfolio.cli sync --person NAME --dry-run` lists `plan latest ...` lines.

### One-time backfill from a CSV (no provider, no Wealthfolio)

The accumulation starts on the day you switch it on. The days between the purchase and that day are filled once from a file
you write (or export from your own notes): header `date,isin_or_symbol,price,currency`, ISO dates, a dot as the decimal
separator, `currency` may be empty (the instrument's). Each row must match an instrument you already have, by ISIN or ticker.

```
date,isin_or_symbol,price,currency
2026-11-20,XX0000000000,0.9931,EUR
```

(The ISIN above is a placeholder: use your own.) The price is stored **as given**: write fractions for a bond held as
nominal, or pass `--factor 0.01` with a percent file. Preview first, then commit; both print counts and line numbers only:

```
python -m finance_agent.native.portfolio.cli quotes preview --person NAME --file /path/quotes.csv [--factor 0.01]
python -m finance_agent.native.portfolio.cli quotes commit  --person NAME --file /path/quotes.csv [--factor 0.01]
python -m finance_agent.native.portfolio.cli recompute --person NAME
```

Rows become **manual quotes owned by you** (they win over any provider close of the same day and change nobody else's
valuation); `--kind derived` stores them as derived closes instead. A line that is not a valid quote (bad date, non-positive
price, a future day) or names no instrument of yours is listed by line number (header = line 1) and skipped; the exit code is 1
then. Running the same file again rewrites the same rows. The command never reads or writes Wealthfolio: if its manual quotes are
what you want, export them from Wealthfolio yourself into this CSV layout.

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
   The opt-in providers of the registry (section above) add theirs only when you switch them on:
   `www.alphavantage.co`, `api.marketdata.app`, `api.metalpriceapi.com` (or `api-eu.metalpriceapi.com`),
   `home.treasury.gov`, plus the hosts you list yourself for the Boerse Frankfurt endpoints (history and latest) and your own sources.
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

## Instrument kinds and asset classes

Every instrument has a `kind` (the wrapper: `equity` = a single share, `bond`, `etf`, `fund`, `cash_equivalent` = a money-market fund,
`crypto`, `metal`, `manual`) and an `asset_class` (what it is exposed to: `equity`, `bond`, `cash`, `commodity`, `crypto`,
`real_estate`, `mixed`, `other`). A new instrument gets both from a provider's quote type when the provider states one, otherwise from
deterministic rules on the name (`native/portfolio/taxonomy.py`; no model). `class_source` records who chose: empty = never
classified, `auto` = a rule, `manual` = the person. A `manual` choice is never changed by an import, a rule or a reclassify run.
The allocation «by type» shows one slice per kind; a money-market fund is counted with the cash balances as liquidity.

```
python -m finance_agent.native.portfolio.cli instrument classify  --person NAME [--apply] [--redo-auto]   # dry run unless --apply
python -m finance_agent.native.portfolio.cli instrument set-class --person NAME --instrument ID [--kind K] [--asset-class C]
```

Migration `native/schema_portfolio_class.sql` (idempotent, additive: `class_source text NOT NULL DEFAULT ''`, applied with the
portfolio schema); rollback `schema_portfolio_class_rollback.sql` (roll the code back first). Reading falls back to the rules for
rows whose `class_source` is empty, so screens are right before the first `classify --apply`.
