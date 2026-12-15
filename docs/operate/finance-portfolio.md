# ERI Finance, native portfolio: positions, lots, performance without a wrapper

The native mode of ERI Finance can value your investments itself, as Wealthfolio does: positions with prices, lots, realised and unrealised gain, income,
time-weighted and money-weighted returns, allocation by class, region, sector and currency. Specification: SPEC §942. **Status: specified; nothing here
exists until the slices of §942.15 are built, and everything is off by default.** The wrapper mode is untouched and keeps working.

## Switch it on (once implemented)

| Variable (finance-agent) | What |
|---|---|
| `FINANCE_PORTFOLIO_ENABLED` | `1` turns the native portfolio engine on (it also needs `FINANCE_NATIVE_ENABLED`) |
| `FINANCE_PORTFOLIO_STALE_DAYS` | how many calendar days an old closing price is still shown as "carried" (default 5) |
| `FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY` | daily cap of market-data requests per provider (default 300) |
| `FINANCE_PRICE_<ID>_KEY_FILE` | **your own** key for an optional price provider, as a host file (mode 0600). No key, no call. There are no shared keys |
| `FINANCE_JUSTETF` | `0` switches off the justETF page reading (region and sector then come from your manual assignments) |

1. **Prices.** Yahoo Finance is the free default. Other providers (Alpha Vantage, MarketData.app, Boerse Frankfurt, a metals-price service, US Treasury,
   your own JSON or CSV source) are opt-in, each with its own key file, daily cap and cache; free tiers are small, so the sync asks for a date range per
   instrument, never one request per day. Daily security prices update by themselves. Check each provider's terms yourself; ERI cannot promise them.
2. **Bring your activities.** Import a broker statement (CSV, OFX, QIF) with a saved column mapping; you always see a preview ("N new, M already
   present, K doubtful") before anything is stored, and importing the same file twice changes nothing. Or enter activities by hand, or let the assistant
   propose them (you approve each on a card). **Or import your existing Wealthfolio history**: read only, with a boundary date you choose; ERI never
   writes to Wealthfolio.
3. **Check against Wealthfolio.** `python -m finance_agent.native.portfolio_parity` runs the native engine on the same activities and compares cash,
   positions, cost, value, realised gain, income, returns and allocation. The report lists differences by an opaque id with a day and a delta, never a
   name or an amount; you sign off the known ones. Passing means every difference is explained, not that the two are identical: the report says which
   layers could not be compared.
4. **Switch per person.** The switch for investments (Finance setup screen, SPEC §924) is offered only after the history import is committed and the
   last parity run is clean. Nothing is moved: Wealthfolio keeps its data, and going back is one setting.

## What you must know

- **Cost basis**: FIFO by default, or average, LIFO, HIFO per account; the moving average is always shown as a second realised figure. **None of this
  is tax advice.** Italy and France have their own conventions; ERI does not compute taxes, wash-sale rules or loss carry-forward. Ask your accountant.
- **Missing prices are never zero.** A position without a recent price is shown as carried, stale or missing, is left out of totals when missing, and
  appears on the Today screen as a card.
- **Corporate actions** other than splits (spin-offs, mergers) are entered by hand with a template in the first version.
- **Privacy**: providers receive symbols, ISINs, currency codes and date ranges only, never an amount, a quantity or who you are.
- **No lock-in**: the whole portfolio exports as activities (NDJSON) and prices (CSV), importable elsewhere.
- **Rollback**: unset `FINANCE_PORTFOLIO_ENABLED`; the tables stay and nothing else changes. `schema_portfolio_rollback.sql` removes them (take a dump first).
