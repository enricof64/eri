# Native portfolio: store, prices and activity entry (SPEC 942, slice P3)

Off by default. Nothing here runs unless `FINANCE_PORTFOLIO_ENABLED=1` **and** `FINANCE_NATIVE_ENABLED=1`; the Finance agent prompt is
untouched and no route or screen changes (those are other slices). This page is the operator's view of the store, the price layer and
the three ways an activity gets in. Wealthfolio is not read or written by anything described here.

## Schema

`finance_agent/native/schema_portfolio.sql` (idempotent, applied by the owner role of the `finance` schema after `schema.sql`) and
`schema_portfolio_rollback.sql`. Take a dump first: `finance.activity` holds the non-derived facts of the ledger (and `finance.sale_lot_match`, added by `schema_portfolio_match.sql`, the matches the person made by hand of a sale to purchase lots: an input of the recompute, see `finance-books.md`; the export package does not carry them yet, so dump the table too); lots, disposals, positions and
snapshots are derived and can be dropped and rebuilt (`recompute --full`). Provider prices and FX are market data shared by everybody
(`person = ''`); a manual quote belongs to its owner and never changes anybody else's valuation.

## Prices and FX

* Order: manual quote, then the registry (installer's priority, per-kind and per-instrument choice, breaker, daily cap), then the stored
  history and the stale cache answer (`stale`), then `missing` (never zero).
* **FX prefers the ECB** (free, keyless, official, euro crosses computed in exact decimals); Yahoo and Alpha Vantage are fallbacks. A
  currency the ECB does not publish falls through with no penalty. Override with a per-kind setting (`finance.market_setting`).
* **One request per listing per run**, from the first day the coverage rows do not hold; `no data` is a coverage row too. A capped,
  failed or stale answer never writes coverage. With a small cap the listings covered least recently go first.
* The call ledger is Postgres (`finance.market_call`). An unreadable ledger means **no request at all**.
* **Unadjusted prices.** Providers such as Yahoo return split-adjusted closes; they are stored as received and read back at the
  as-traded level from the recorded SPLIT activities (and `finance.split_event`). A day-to-day move above
  `FINANCE_PORTFOLIO_SUSPECT_PCT` (default 40), compared across any recorded split, is kept and flagged `suspect`, never rewritten.
  The flag is computed when the history is read, from the reader's own splits. Record a split before trusting history that crosses
  it. A stale cache answer is reported, never stored.
* `FINANCE_PORTFOLIO_STALE_DAYS` (default 5) is how long a last known close counts as `carried`;
  `FINANCE_PORTFOLIO_MAX_CALLS_PER_PROVIDER_DAY` (default 300) caps each provider.

## Importing a broker statement or CSV

`python -m finance_agent.native.portfolio.cli import preview|commit --person NAME --account ID --file F [--mapping M.json]`

`preview` writes nothing and prints counts (`new`, `already_present`, `doubtful`, `instruments_to_resolve`, `bad_lines`) and a plan id;
`commit --plan-id` imports exactly that. Importing the same file twice, or an overlapping statement, adds nothing twice. A row that looks
like one already held (same type, instrument, quantity and amount, within three days) is doubtful and imported only on request. A row
whose instrument cannot be resolved (or has several listings) stops by itself until the person chooses.

A mapping is JSON with these keys: `columns` (role to header name or 0-based index), `type_map` (the broker's label to `TYPE` or
`TYPE:subtype`), `default_currency`, `delimiter`, `decimal`, `date_format`, `skip_lines`, `has_header`.

| Role | Meaning |
|---|---|
| `date` | required; business date |
| `type` | the broker's label; without it the sign of `amount` decides DEPOSIT or WITHDRAWAL (a cash statement) |
| `symbol`, `isin`, `name` | ticker or ISIN, a separate ISIN column (preferred), the security's name |
| `quantity`, `unit_price`, `amount`, `fee`, `tax` | magnitudes; `amount` is net of fee and tax; price or amount may be derived from the other |
| `currency`, `ratio`, `note` | three letters; new units per old unit for SPLIT; free text |

The repository ships the mechanism, an English generic vocabulary (buy, sell, dividend, interest, fee, tax, split, deposit, withdrawal,
transfer in/out, conversion, credit, bonus) and no list of brokers: an installer saves their own mapping with their own words. Example
for an invented broker that writes Italian labels and decimal commas:

```json
{"columns": {"date": "Data", "type": "Operazione", "symbol": "Titolo", "quantity": "Quantità", "unit_price": "Prezzo",
             "amount": "Importo", "fee": "Commissioni", "currency": "Valuta"},
 "type_map": {"Versamento": "DEPOSIT", "Acquisto": "BUY", "Cedola": "DIVIDEND"},
 "delimiter": ";", "decimal": ",", "date_format": "%d/%m/%Y", "skip_lines": 1}
```

Without `--mapping` the header is guessed (English words); if the date and an amount or quantity column are not found the import
refuses and says so.

## Other commands

* `instrument add|waiting|choose|map --person NAME ...`: create an instrument (`--manual` for one priced by hand), list the identifiers
  an import could not decide with their candidates, pick one (`--pick N`), or map an identifier (for example the id a wrapper used).
  An ambiguous identifier is never picked for you.
* `sync --person NAME [--dry-run] [--max-requests N]`: backfill and update prices and FX; `--dry-run` prints the planned requests and
  makes none.
* `recompute --person NAME [--account ID] [--full]`: rebuild lots, positions and snapshots from the account's dirty watermark (or all).

Exit codes: 0 done, 1 done with something to look at, 2 refusal (flag off, no database or ledger, a file that is not the previewed one).

## What is not verified

SQL runs only against a fake driver in the tests (no PostgreSQL in CI): apply the schema to a throw-away database before the first use.
No provider was called: endpoint shapes come from the P2 adapters and the ECB module already in the repository.
