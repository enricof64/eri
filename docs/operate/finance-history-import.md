# Importing history from the host workflow's table, and checking parity (SPEC §934)

For operators who used a host-side workflow that downloads bank movements into a `raw_transactions` table and who move to the native mode. History is
copied **once, before a hard boundary date**; from that date the native feed runs. Nothing is merged. Off by default: nothing happens unless you run the commands below
(`FINANCE_NATIVE_ENABLED=1`).

The encrypted raw ledger gets the same history through `finance-migration-from-workflow.md`; run that first (ledger parity), then this one.

## What the connector reads

Table `public.raw_transactions`, read-only. Columns used (the startup check names any that is missing or has an unexpected type):

| Column | Type family | Used for |
|---|---|---|
| `provider` | text | source label `legacy:<provider>`, id namespace |
| `enable_banking_acct_id` | text | the provider's account uid kept on the row |
| `wealthfolio_account_id` | text | the workflow's account id (mapped by an alias to a native account) |
| `transaction_id` | text | stable id, hashed into the fingerprint |
| `date` | date (or timestamp) | booking day |
| `amount` | numeric | amount; some providers store it positive plus an activity type |
| `currency` | text | currency |
| `description` | text | description of the imported movement (never printed) |
| `raw_json` | json/jsonb | only three scalars extracted in SQL: `activity_type` (or `activityType`), `entry_reference`, and "is not null" |

Assumptions: `amount` is signed for bank feeds; rows with a positive amount and an outflow `activity_type` (WITHDRAWAL, TRANSFER_OUT, FEE, TAX) are outflows
(the sign convention the wrapper's views already apply); a zero amount is not cash flow. Other columns (import flag, activity id, `imported_at`) are not read.
Check anything about your table with `python -m finance_agent.native.history check`.

## The read-only role

Create it once as the owner of the database that holds the table: `integrations/portfolio-tracker/sql/readonly-role.sql` (it grants `SELECT` on that one table). A
stricter variant, enough for this connector, is a column-level grant: `GRANT SELECT (provider, enable_banking_acct_id, wealthfolio_account_id, transaction_id,
date, amount, currency, description, raw_json) ON public.raw_transactions TO <role>` instead of the table grant. Put the DSN in a host file and point
`FINANCE_PG_DSN_FILE` at it (the same variable the wrapper's bank views use). The command refuses to run if the role is a superuser or can insert, update, delete
or truncate **any** table, and refuses a DSN that is the native store's. ERI does not create the role.

## Procedure (one pilot account first)

1. Snapshot: dump the table and the `finance` schema. Set `FINANCE_HISTORY_BOUNDARIES_FILE` (a host file ERI can write, readable by the feed in §935).
2. `history accounts` lists the legacy accounts (id, provider, count, range; no names). `history alias set --person P <legacy id> <native account id>`.
3. `history preview --person P --boundary 2026-07-01 --account <legacy id> --json`: counts only. Look at doubtful, without-id and refusals.
4. `history commit ... --expect-new N --expect-doubtful K` (copy N, K from the preview). Re-running adds 0.
5. `history parity --person P --boundary 2026-07-01 --from <date> --to <date> [--account ...] [--signoff file.json]`. The history side must pass (the
   doubtful rows show as `missing`: decide each one and sign it off with its id). During the parallel run, compare the overlap days against the native feed.

Rollback of an import (take a dump first): `DELETE FROM finance.transaction WHERE account_id = '<id>' AND source LIKE 'legacy:%'`, then remove the account
from the boundary file.

## Matching rules and false-match risk (parity)

Per account, one-to-one: same entry reference and amount (only when both sides carry the reference); same day and amount to the cent (multiset: two identical
coffees match two); same amount within 3 days with a single candidate each way, reported as `date_shift` for sign-off. Text is never compared and the amount is
never fuzzy. Two different payments of the same amount on the same day can be paired wrongly; counts and sums remain right.

## Privacy

Reports hold counts, dates, sums and opaque difference ids: no description, counterparty or transaction id. Do not paste the table or its rows anywhere.

| Variable | What |
|---|---|
| `FINANCE_PG_DSN_FILE` | DSN file of the read-only role on the legacy table |
| `FINANCE_HISTORY_BOUNDARIES_FILE` | JSON file `{"<native account id>": "YYYY-MM-DD"}`, written by `commit`, read by the feed |
