# ERI Finance, native portfolio: positions, lots, performance without a wrapper

The native mode of ERI Finance can value your investments itself, as Wealthfolio does: positions with prices, lots, realised and unrealised gain, income,
time-weighted and money-weighted returns, allocation by class, region, sector and currency. Specification: SPEC §942. **Status: specified; nothing here
exists until the slices of §942.15 are built, and everything is off by default.** The wrapper mode is untouched and keeps working.

## Switch it on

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
3. **Check against Wealthfolio.** `python -m finance_agent.native.portfolio.parity` runs the native engine on the same activities and compares cash,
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

Related pages: [market data providers](finance-market-data.md) (prices, FX, keys, caps) and [the portfolio store](finance-portfolio-store.md) (schema, price sync, statement import, manual entry).

## Bring your Wealthfolio history, then check it (operator section)

Read-only on Wealthfolio, always: nothing here can write to it (the connector has no write method). Both commands refuse to run unless
`FINANCE_PORTFOLIO_ENABLED` and `FINANCE_NATIVE_ENABLED` are on. They use the same host files as the native-to-Wealthfolio feed for the
Wealthfolio address and password (`FINANCE_FEED_WF_URL` or `WEALTHFOLIO_URL`, and `FINANCE_FEED_WF_PASSWORD_FILE`); there is no second credential store.
Output is counts and opaque handles; no name, ticker, ISIN, comment, Wealthfolio id or amount is printed.

### 1. Import (`python -m finance_agent.native.portfolio.wf_import`)

1. Make the native investment accounts (Finance setup) and map each Wealthfolio account to one: `wf_import alias set --person NAME WEALTHFOLIO_ID NATIVE_ID`
   (the alias table is the one of the cash history import; `alias list` shows it; `accounts` lists what Wealthfolio has).
2. Pick the **boundary date** and give it on every run: `--boundary YYYY-MM-DD`. History is imported strictly **before** it, entry in ERI starts **on** it;
   an activity is on one side only. There is no default. The date is recorded per account in the host file
   `FINANCE_PORTFOLIO_BOUNDARIES_FILE` (its own file: the bank feed's boundary file is never touched) and a run with another date is refused.
3. `wf_import preview --person NAME --boundary D --account WEALTHFOLIO_ID [--account ...]` writes nothing and prints: `new`, `doubtful` (the same Wealthfolio id twice),
   `present`, `waiting_rows`, and per account how many rows it skipped and why (feed rows, drafts, unsupported types by name, rows from the boundary on).
4. `wf_import commit ... --expect-new N --expect-doubtful M` recomputes the plan and refuses unless the numbers are the preview's. A second run adds nothing.
   Import all the accounts of a transfer in the same run: two NEW legs of one transfer between two imported accounts are paired as an internal transfer. A leg imported in an earlier run is never paired later (the plan counts `unpaired_transfers`; fix those by hand).

What it does with each Wealthfolio row: maps the activity type (the vocabulary is the same), writes the cash or the units, keeps the fee inside the activity
(never subtracted twice: for a buy or sale ERI derives the cash from quantity, price and fee), skips rows ERI's own feed wrote
(`[eri-feed:...]`) and drafts, and keeps only a content hash and a fingerprint of the Wealthfolio id, never the id.
A row **changed in Wealthfolio later** is reported (`changed_upstream`) and never overwritten; one **deleted there** is reported (`gone_upstream`) and never voided.

**Instruments** are matched only by what is already in ERI: the `wealthfolio` asset id, the ISIN, the ticker (aliases of SPEC 942.3.1). Nothing is guessed and no
provider is asked. An unmapped or ambiguous instrument goes to the **review list** (preview prints an opaque handle per instrument and the number of rows it blocks;
`--review-file PATH` writes the identifiers to a local file, mode 0600, for you). It stops **only its own rows**; map it (`portfolio.cli instrument add|map`) and re-run:
the waiting rows come in, the others are already present. `--create-instruments` creates the missing ones from exactly what Wealthfolio states (a valid ISIN or a ticker,
plus the quote currency); anything less stays on the review list.

**Correcting one activity from the command line** (an operator without an app session; the person's screens do the same through the approval card):
`portfolio.cli activity correct --person NAME --activity-id ID [--day D] [--quantity Q] [--unit-price P] [--fee F] [--dry-run]` writes a NEW row that
supersedes the old one (the old row stays, for the audit trail) and marks the account dirty; run `recompute` after it. Undo = `activity void` on the NEW id
(the old row is live again); `activity restore` undoes a void. Output is ids and counts only. Take a database dump first.

**Cost-basis method and currency** of each account are read from Wealthfolio when it states them (`methods --person NAME --account ID`) and are only **proposed**;
`methods ... --apply` is your explicit confirmation. When Wealthfolio states none, the checker assumes its documented default, FIFO.

### 2. Parity (`python -m finance_agent.native.portfolio.parity`)

`parity --person NAME --boundary D --account WEALTHFOLIO_ID [--account ...] [--to DAY] [--signoff F.json] [--tol layer=value] [--json] [--report-file F] [--record]`

Read-only and repeatable. Exit code **0** pass, **1** fail, **2** refusal (flag off, unreadable source, an account without alias, no recorded boundary, another boundary,
`--to` in the future). It compares, with the tolerances of SPEC 942.9 (override per run with `--tol quantity|cash|cost|value_pct|value_abs|price_pct|realised|income|twr|mwr|allocation=...`):

| Layer | What |
|---|---|
| `ledger` | every Wealthfolio activity against the native row it became: missing, extra, date shift, quantity, price, fx, amount, split ratio, boundary violations |
| `positions` | quantity per instrument and cash per currency (today) |
| `cost` | cost basis per position, only when both sides use the same method |
| `valuation` | total value of the account (today), and a per-day series when Wealthfolio can give one |
| `prices` | native close against Wealthfolio's quote on month ends and the last day |
| `realised`, `income` | realised gain per year (when Wealthfolio gives it), dividends and interest per year |
| `performance` | time-weighted and money-weighted returns for 1M, 3M, YTD, 1Y, ALL, per account and total, only when the valuation layer is clean |
| `allocation` | asset and currency slices; the classification dimensions (type, class, region, sector) are another data source and are listed as informational |

Reading the report: a difference has an **opaque id** (it includes the compared numbers, so a sign-off expires when they change), the layer, the kind
(`missing`, `extra`, `value`, `date_shift`, `price_difference`, `boundary_violation`, informational `source_difference` and `method_difference`), a day, the field and a delta.
A missing or extra item has no delta at all. Accounts and instruments are handles (`acct-...`, `pos-...`); `--show-accounts` prints the account handles next to the ids you typed.
Sign off a known difference with `--signoff F.json` (`{"<id>": "why"}`); **pass means every blocking difference is signed off and something was compared**, not that the two are identical:
the report lists, per layer, what **could not be compared and why** (no per-day figure from Wealthfolio, different cost-basis methods, the two ledgers differ after the boundary,
Wealthfolio's figures are for today only, ...).

Wealthfolio's **current** figures (holdings, valuation, returns) are compared only for today and only while both ledgers hold the same number of activities from the boundary on:
keep entering new activities in both, or the checker says it cannot compare.

### 3. Probation

`--record` (only for a run for today) appends the run to `FINANCE_PORTFOLIO_PARITY_STATE_FILE` (JSON, mode 0600, dates and counts only; written only with `--record`). Run it **daily** (a dry run, with an alert on a new
unsigned difference). The switch slice reads it with `probation_status`. Rules: a day counts once (a second run that day replaces it); a failing day **or a day without a run** resets the streak
to zero; a run that compared nothing is not a pass; the coverage flags count only inside the current streak: a **month end** (the valuation compared clean on a month end), a **dividend** (the history holds one and the positions, cash and valuation of the run compared clean) and a **split** (when the history has one and the positions compared clean);
**ready** after 30 clean consecutive days with the three flags; **eligible** only when the last pass is also at most 7 days old. A missing or unreadable file means nobody is eligible.

#### Operating the probation

* **Where the file lives.** `FINANCE_PORTFOLIO_PARITY_STATE_FILE` if set; otherwise `portfolio-parity-state.json` **in the folder of `FINANCE_PORTFOLIO_BOUNDARIES_FILE`**; with neither set nothing is recorded and nobody is eligible (fail closed, never a guessed path). The folder must be mounted read-write into the finance container (it is the same folder as the boundary file); the cron job and the app run in that one container, so they always agree on the path.
* **The daily job.** `scripts/finance-portfolio-parity.sh PERSON BOUNDARY ACCOUNT [ACCOUNT ...]` runs the parity with `--record` in the container and logs only the headline and the probation line (differences carry amounts and never reach the log). Exit 0 clean, 1 a blocking difference, 2 refused, 3 bad usage. One crontab line per person, after the prices job (host cron, minimal PATH, own `flock`):

```
47 6 * * *  /usr/bin/flock -n /tmp/finance-parity.lock /bin/bash /opt/eri/scripts/finance-portfolio-parity.sh alice 2026-01-01 acc-1 acc-2
```

* **Where it stands.** `GET /v1/finance/view/native/portfolio/status` (probation days, streak, last pass) or the switch card. A day without a run resets the streak, so a failing cron is a visible delay, never a silent pass.

### Screen writes and the source

`FINANCE_PORTFOLIO_SCREEN_WRITES=1` lets a person who is on the **native** source record, correct, delete and restore activities from the app. The write is refused for a wrapper person (409 `not_native`) and also while the read path is not wired (409 `read_path_off`: no source on the app, or a flag off). Reason: a person who is switched must read the same ledger they write; the write gate and the read gate use the same rule (an active `native` choice in `finance.portfolio_setting`). Switching back to the wrapper closes the writes again at once.

### What is not verified

Written down so the first real run can settle it (each is one table in `wf_import.py` `MAPPING` or a parser in `parity.py`): the field that carries a split ratio (the importer reads `splitRatio`, then `amount`);
whether a dividend amount is gross or net of withholding (assumed net, the withholding in `tax`); the direction of `fxRate`; whether a buy's `amount` includes the fee (assumed yes: ERI derives it);
the time zone of a timestamp (the first ten characters are the day); the key of the cost-basis method on a Wealthfolio account (unknown: nothing is proposed); the shape of cash holdings, of the quote
history and of the performance summary (the money-weighted figure is read from `annualizedIrr`, else `irr`). The REST connector is not exercised against a live Wealthfolio by this slice, and the database route is not built. Realised gain by year, a per-account
daily valuation and a total return are not offered by the REST reads used here: those layers say so instead of being rebuilt from the same activities.

<!-- slice P6 (cut-over, rollback, export): begin -->
## Cut-over, rollback and export (operator section, slice P6)

Everything here is **off** unless `FINANCE_PORTFOLIO_ENABLED` (which needs `FINANCE_NATIVE_ENABLED`) is on. Nothing in this section flips a flag for you.

### The per-person investment source

Each person reads their **investments** from the wrapper (the default) or from ERI's own portfolio. It is a **separate setting from the bank-data source**: a person can be native for banking and still on the wrapper for investments. The setting is one row of `finance.portfolio_setting`; switching is a flip of that row: **nothing is copied, deleted or moved**, the other side keeps all its data, and the same action switches back.

| Step | How |
|---|---|
| Apply the schema | `PgStore.ensure_schema` applies `schema_portfolio.sql` and `schema_portfolio_switch.sql` after the base schema, **only with the flag on** (flag off: the statements it always ran). The routes also ensure it once per process. Rollback: `schema_portfolio_switch_rollback.sql` (and, if you also want to drop the portfolio tables, `schema_portfolio_rollback.sql`; dump first). |
| Wire it | **Automatic**: with `FINANCE_PORTFOLIO_ENABLED` and `FINANCE_NATIVE_ENABLED` on, `app.py` calls `store_source.install_from_env(app)` at start-up, which puts the native portfolio store, `StorePortfolioSource` (positions, lots, valuation, performance and allocation read from the stored ledger, prices and FX through the same engine as the recompute; no provider call, no write) and the per-person switch on `app.state`. The read adapter then uses the source, wrapped in the gate: a person whose source is `wrapper` gets no native portfolio data, whatever the tables hold. With a flag off nothing is installed and the screens read the wrapper exactly as before. A deployment with its own source still calls `switch.install(app, source)`. |
| Look | The person's screens ask `GET /v1/finance/view/native/portfolio/status`: flag, source, probation days, last recompute, price coverage (counts only), whether the switch is possible and why not. `/status` of the finance service carries `portfolio: wrapper\|native\|preparing` once the person has chosen (absent = the default, the wrapper). |
| Switch | `POST /v1/finance/portfolio/source` with `{"source": "native"}` from the person's own session. It asks for a card on the phone; only «Approve» runs it. No agent tool creates this card. |

**When native is allowed**: the flag is on; the Wealthfolio history is imported (a boundary is recorded for one of the person's accounts, section 1); and the probation of section 3 says `eligible` (30 consecutive clean daily parity runs, one clean month end, one dividend, a split if the history has one, the last clean run at most seven days old). Otherwise the answer is a plain reason, for example «the probation is not over: 12 of 30 clean days».

**Override.** If you decide the numbers are good enough sooner, send `{"source": "native", "override_reason": "<why, at least 10 characters>"}`. The card says so in its title and body, the finance service writes an **audit row** (`finance.portfolio_audit`: person, time, kind `override`, the reason; never an amount) and logs a warning, and the status shows `override: true` until the person switches back. The override passes the history and probation checks only: **the flag is never overridable**.

**Roll back** at any time, also with the flag off, also with the probation lost: `{"source": "wrapper"}` (a card, no reason needed). The native portfolio tables stay; Wealthfolio still holds its own data (spec decision 6: keep it untouched for a further 60 days after the cut-over). Running `schema_portfolio_switch_rollback.sql` is **not** part of a rollback.

### The approved writes

The agent can only **propose** five operations, each as a `finance_write` card the person approves (frozen arguments, decimal strings, never floats): `finance_activity_create`, `finance_activity_supersede`, `finance_quote_set`, `finance_instrument_map`, `finance_cost_basis_set`. They need `FINANCE_WRITES_ENABLED` and `FINANCE_VIEW_ENABLED` like every finance write, and ask nothing while the server's portfolio is off. The Finance agent's prompt is not changed: the guidance is in the tool descriptions.

### Export (no lock-in)

`POST /v1/finance/portfolio/export` (the person's own session, audited before it answers; `?include_provider_prices=true` adds provider closes) returns the whole portfolio as one zip in the format **`eri.finance.portfolio.export/v1`**: `manifest.json` (format, time, per-file SHA-256 and row counts; no person id), `settings.json` (per account: base currency, cost-basis method, tracking, cash handling, tax wrapper, opening date), `instruments.ndjson` (with identifiers), `splits.ndjson`, `activities.ndjson` (the **whole** ledger in the vocabulary of SPEC 942.3.3, corrections and voids included, ids and fingerprints kept), `prices.csv` (`listing,day,close,currency,kind,source`: the person's manual quotes). Numbers are decimal strings. Derived data (lots, positions, snapshots) is not exported: it is recomputed. Two exports of the same state are byte-identical apart from the time in the manifest.

Reading it back: `finance_agent.native.portfolio.export.import_package(store, person, files)` validates the **whole** package first (format, checksums, every row, every reference; errors name a file and a line, never a value) and writes nothing unless all of it is valid; a second import adds nothing; provider closes in a package are skipped (market data is not the person's fact). The target accounts must already exist under the same ids. The round trip (export, import into an empty store, export again) is a test that must show zero differences, and the derived rows recompute the same.

The export is for the owner's own session: keep the file as you would a bank statement (it holds quantities, prices, notes and instrument names).

### What slice P6 did not verify

The Postgres statements of the switch store and the schema text run only against a fake driver in CI (as in slice P3): run `ensure_schema` once on a copy of the database before the first switch. No flag was flipped and no provider was called.
<!-- slice P6: end -->

## Bring the categories you already chose (operator section)

Off unless `FINANCE_WF_CATEGORY_IMPORT=1` (and the native store is on). `python -m finance_agent.native.wf_categories preview|commit --person NAME --wf-db FILE` reads the
category assignments from a **copy** of the wrapper's database (opened read-only, never the live file) and records, for each category you set **by hand**, one learner example
(a correction: merchant key and category, no amount, no description). It puts no category on a movement and creates no rule; the learner then starts from your history instead
of from nothing. The history of the bank accounts was imported from the host workflow, so there is no shared id: a label is matched to a native movement of the same account
(history alias), day and signed amount, identical movements being paired one to one. `preview` prints counts only (labels, matched, new, already present, skipped by reason);
`commit --expect-new N` refuses unless N is the preview's number, and a second run adds nothing. Skipped on purpose: categories the wrapper's own rules assigned, the wrapper's
«internal transfer» category (ERI links the two movements of a transfer instead), labels with no matching movement or no merchant.
