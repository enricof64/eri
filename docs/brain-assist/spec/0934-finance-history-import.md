## 934. ERI Finance: history import from the host workflow's table, and the parity report (2026-12-14, branch `feat/finance-history-import`)

Slice C of the native migration (R4/R5 subset of §925). Builds on §904, §925. Operator guide: `docs/operate/finance-history-import.md`.
Nothing here runs unless an operator starts `python -m finance_agent.native.history`; no flag changes any existing behaviour.

### 934.1 Contract

- **Read-only connector** (`native/rawdb.py`) on the host workflow's `raw_transactions` table. The role must be a non-superuser that can write **no** table
  (`sql/readonly-role.sql`); the connector refuses to run otherwise, and the command line refuses a DSN equal to the native store's. Session read-only,
  statement timeout, only the vetted statements, rows read in 31-day windows. It selects only the columns it needs (9, listed in the operator guide) and
  extracts three scalar keys from `raw_json` in SQL: the document never leaves the database. A startup check names any missing column or wrong type.
- **Hard boundary** (`native/boundary.py`): history is imported strictly **before** a date given on every run (`--boundary`, no default, no environment
  variable); the native feed runs from it. A movement is on exactly one side. A commit records the date per account (`boundary_for(account_id)`, synchronous,
  file `FINANCE_HISTORY_BOUNDARIES_FILE`; unset or unknown is `None`, "no history imported: do nothing"), read by the native-to-wrapper feed (§935).
- **Straight import** into `finance.transaction` with `source = 'legacy:<provider>'` and fingerprint = hash of (native account, provider, the workflow's
  transaction id): a re-run adds nothing (the store's `UNIQUE (account_id, fingerprint)`). Rows without an id use the content fingerprint with a rank.
  The raw ledger is not touched (a later phase may add ledger sightings: the table holds no full account number, so `account_ref` needs a mapping first).
- **Account mapping** `finance.account_alias(system, ref, person, account_id)`, `schema_hist.sql`; `system = 'wealthfolio'`, `ref` the workflow's account
  id (the wrapper account id). Unmapped accounts are reported and refused.
- **Preview then commit exactly that plan**: `preview` writes nothing and prints counts per account (present / new / doubtful, range, rows without
  `raw_json`, rows without id, zero-amount rows, ids shared across accounts). Doubtful = the same (provider, id) twice in one account: not imported, never
  merged. `commit` recomputes the plan and refuses unless `--expect-new` and `--expect-doubtful` equal it, or when the native store already holds feed rows
  before the boundary, or imported rows from it on, or a different boundary is recorded.
- **Sign convention** is the wrapper's (`cashflow._signed`): kinds WITHDRAWAL/TRANSFER_OUT/FEE/TAX are made negative; zero amounts are not cash flow.
- **Parity** (`native/parity.py`, `history parity`): read-only and repeatable. Per account: rows, sum, date range, per-day counts and sums, per-month sums,
  the differences. Differences carry an opaque id, kind (`missing`, `extra`, `date_shift`, `boundary_violation`), day and amount; never a description,
  counterparty or raw id. Pass = every difference is signed off (`--signoff` JSON `{id: note}`). Exit code 0 pass, 1 fail, 2 refusal.

### 934.2 Matching and its false-match risk

Descriptions differ between the two systems, so the text is never compared. Per account, one-to-one: (A) same bank entry reference when both sides carry one
and same amount; (B) same day and same amount, as a multiset; (C) same amount within `--tolerance-days` (3) with a single candidate each way, reported as
`date_shift` for sign-off. Amount is never fuzzy. Risk: B and C can pair two different payments of the same amount on the same day (or within the tolerance);
counts and sums stay correct, only the pairing may be wrong, which is why C is reported. Tier A is dormant today: the native store does not keep the bank's
entry reference, so only rows that carry it (a future source) use it.

### 934.3 Not done

Ledger sightings for history; comparison against Wealthfolio activities and against the bank's closing balance; HTTP routes or agent tools; export of the
operator-shaped CSV; the per-account purge of an import (documented SQL only). Never run against a real table: tests use invented rows and a fake driver.
