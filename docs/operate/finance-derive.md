# ERI Finance: the native store as a copy derived from the raw ledger (SPEC §925 C8-a)

The raw ledger (`finance.raw_*`, encrypted, append-only) keeps every transaction untouched. `finance.transaction` is the native store the
screens read and where the person (or the finance agent) may change things: categories, rules, links, splits, notes. `native.derive` copies
from the first to the second. It only READS the ledger (neutral columns, never a payload) and only WRITES `finance.transaction`.
Off by default: `FINANCE_DERIVE_ENABLED=1`, which also needs `FINANCE_RAW_ENABLED=1` and `FINANCE_NATIVE_ENABLED=1` and the raw key file.

## What it does

* A native row carries `raw_id` (unique) and `normaliser_version`. Deriving twice is the same as deriving once.
* Only records with a **booked** sighting are derived; a pending-only record is ignored until it books.
* Rows already in `finance.transaction` without a `raw_id` (the sync job's dual write, a history import, an old statement import) are
  **attached**, not duplicated: a record is paired with one row, as a multiset over (account, day, signed cents, folded description).
  Their category and notes are untouched. A row that pairs with nothing is reported as `legacy_only` and kept.
* `loose_pairs` counts records that would be inserted although a legacy-only row has the same day and amount but another text. A high
  number means the two sides describe the same movements differently: look before `apply`, nothing is attached on a text mismatch.
* If one ledger account maps to two active native accounts (after a bank re-link: new session, new account ids) its records are **not**
  derived and `ambiguous_refs` says so. Confirm the mapping (`finance-provider-switch.md`) and deactivate the old native account first.
* Never deletes, never overwrites a category, never writes a `raw_*` table. A purge of the ledger does not delete native rows
  (no foreign key on purpose).

## Commands (host job or operator, `docker exec ... /usr/local/bin/python3 -m finance_agent.native.derive`)

```
derive preview [--person P] [--account ID]     # counts only, writes nothing (status is an alias)
derive apply   [--person P] [--account ID]     # one transaction per account, under a per-person lock; idempotent
```

Output is counts and opaque ids only. Run `preview` first; the numbers to expect on a first run over a migrated history are
`attach` ≈ the rows already in the native store and `insert` ≈ what the ledger has that the native store does not.

## Schema and rollback

`native/schema_derive.sql` (additive, applied by the command itself, twice is fine). Rollback: `native/schema_derive_rollback.sql` drops the link
(`raw_id`, `normaliser_version`); no transaction is deleted. Turning the flag off is enough in normal life.

## Limits of this first slice

Re-deriving rows when the normaliser changes is not done (the version is stored for a later dry-run diff). The record's date is the first
sighting's, so a pending sighting that books on another day keeps the pending day. 

## The sync in derive mode

With `FINANCE_DERIVE_ENABLED` the daily `native.sync` stops writing `finance.transaction` itself: each account's download goes to the raw
ledger and the native rows are then copied from it (`derived: inserted=.. attached=..` in the output). If the ledger refuses (no key, store
down) the rows are written the old way so a day's download is never lost, and the next derive ATTACHES them to their raw record. If a ledger
account maps to two active native accounts (a re-link) the sync reports `derive: ambiguous_account_ref`, writes nothing native for it and the
data stays safe in the ledger. Run `derive preview` before the first day you switch it on.
