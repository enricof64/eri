# ERI Finance: moving the bank feed from the host workflow into the encrypted raw ledger

SPEC §925.3 (R5). For the operator who today has a workflow that downloads bank movements into a table (`raw_transactions`) and an
open-banking application whose sessions the native sync can adopt. Result: the same history, encrypted at rest, in ERI's own append-only
ledger, with the native sync writing new movements into it, and the workflow paused. **Nothing in this runbook deletes anything**, and every
command below is yours to run: ERI never runs it for you.

## Where this sits in the cutover

`finance-cutover.md` is the master sequence (phases 0 to 6, call budget, adoption of the existing bank session). This runbook is the
**ledger half of its phase 2**: the encrypted ledger gets the history. Until the screens read the ledger (SPEC §925 C8-a) the native views still
read `finance.transaction`, so the history **also** has to go through `finance-history-import.md` (§934, with its own parity). Order for one person:

1. this runbook, steps 0 to 6 (ledger migrated, ledger parity passed);
2. `finance-history-import.md` (native tables, its parity passed);
3. `finance-cutover.md` phases 3 to 6 (adopt the session, parallel run, switch), with step 7 below as the ledger check of phases 3 and 4.

## How "duplicate the database" is meant here

The ledger holds encrypted payloads, so the plain table can never *be* the ledger. The two copies are therefore:

| Copy | What | Written by | Kept |
|---|---|---|---|
| **Backup** | the nightly dump of the source database plus a dump taken at the freeze (step 3) | nobody | at least 60 days and until one consent renewal and one month end have run natively |
| **Source for the migration** | the freeze dump **restored into a separate, frozen database**, read through a SELECT-only role | nobody (SELECT only) | until step 9 |
| **Native ledger** | the encrypted `finance` schema of the native database | the migration, then the native sync | for ever (retention: for ever, optional purge) |

## 0. Prerequisites (once, before any real data)

1. **The key** (section "Key handling" below): generated, stored in the password manager and in a second, separate backup, mounted read-only,
   `FINANCE_RAW_KEY_FILE` pointing at it. Without it the ledger refuses to start (`raw_key_missing`): there is no plaintext fallback.
2. `FINANCE_NATIVE_ENABLED=1`, `FINANCE_RAW_ENABLED=1`, the native database role (`integrations/portfolio-tracker/sql/finance-native-role.sql`) and the
   **SELECT-only** role for the source table (`integrations/portfolio-tracker/sql/readonly-role.sql`). The tool refuses a source role that can write
   anything, a superuser, and a source DSN equal to the native one.
3. A **plan file** (JSON, yours, never committed):
   `{"person": "<your person id>", "accounts": {"<workflow account id>": {"key": "<stable label>", "number_file": "<optional>"}}}`.
   `number_file` is a file (mode 0600) with the account's full number: the ledger account is then the salted hash of that number, which is
   exactly what any provider that exposes the number will compute, so a later provider needs no mapping. Without it the account is derived
   from the label and the bridge to the native provider's account is a confirmation (step 7).
4. Free disk and a quiet moment: the run reads the table one account-month at a time and writes one transaction per window.

## 1. Rehearsal (scratch, throwaway)

Restore last night's dump into a **scratch** database (a disposable container, never the production server), create the two roles there, point
`FINANCE_PG_DSN_FILE` and `FINANCE_NATIVE_PG_DSN_FILE` at it and run steps 5 and 6 completely. Delete the scratch database afterwards. The
tests of this repository do the same with invented rows (`tests/test_raw_pg_real.py`, `ERI_TEST_FINANCE_PG_ADMIN_DSN`).

## 2. Pause the workflow

Deactivate the workflows that download and import movements (do not delete them). Note the date of the last import: from now on the table only
shrinks in relevance, it never grows. If a run was in progress, wait for it to end before step 3.

## 3. Snapshot

Take a dump of the source database and of the native database, copy both off the machine's disk set, and check that the key file is in both of
its backups. This dump is the **backup copy**: write down where it is.

## 4. The source for the migration

Restore the freeze dump into a **separate database** and read that one through the SELECT-only role. Do not read the live table: parity is only
meaningful against a source that cannot change, and the ledger is append-only, so a source row that changes after the run can never be
reconciled (it would come back as a second record, or be refused). If the source changes after a run for any reason, **stop and investigate**;
do not re-run to "catch up".

**The plan file is irrevocable once `run` has written.** A ledger account is the salted hash of the full number (when you give `number_file`) or
of the label; a wrong choice is permanent, shows up as "ledger accounts outside the plan" in every later parity, and cannot be edited in an
append-only ledger. `plan` prints an opaque 8-character label per account. Do the rehearsal and the real run with the SAME plan file; the labels
depend on the person's salt, so on a scratch ledger compare the account list and the counts, on the real one compare the labels of `plan` and `run`.

## 5. Migrate (idempotent, in batches, resumable)

```
python -m finance_agent.native.rawmigrate check
python -m finance_agent.native.rawmigrate accounts
python -m finance_agent.native.rawmigrate plan --plan-file plan.json            # dry run: writes nothing, not even the person's key
python -m finance_agent.native.rawmigrate run  --plan-file plan.json --cursor cursor.json
```

* A **window** is one workflow account times one calendar month, written in ONE transaction. The cursor file lists the finished windows and is
  replaced atomically after each one. Kill the process whenever you like: run the same command again. A window the cursor does not know is
  simply planned again and found already present, so losing the cursor is safe too. `--limit N` stops after N windows.
* One source row is one *sighting*; its transaction id is kept as an alias (an id that occurs twice in the table is replaced by a derived one:
  never merged). The row's original JSON is the encrypted payload. Zero-amount rows (securities trades) are not cash flow and are counted, not
  migrated, exactly as the wrapper's views treat them. Signs follow the wrapper's own rule (outflow activity types are negative).
* The same movement held by two workflow sources (the live feed and a backfill) becomes ONE record with two sightings, with the wrapper's own
  rule (same day, amount, currency). Two different payments of the same amount on neighbouring days are never merged: the fuzzy tier is off.
* The run stops at once, before the cursor moves, if the ledger answers `doubtful` (it should not: no fuzzy matching) or refuses a window.
* On `plan` the second and later sources of a window are counted against the ledger as it is, so on an empty ledger `new` is an upper bound.
* The text of a record is the bank's own wording when the stored original object parses with the bank adapter (the workflow's column otherwise).
  That is what lets the native download of the overlap week find the same fingerprints instead of duplicating. A row whose object does not parse
  falls back to the column, and then the overlap relies on the fuzzy tier and on your answers to the doubtful pairs (step 7).
* **Refusal:** the run refuses (`account_has_native_data`) an account whose ledger already holds sightings written by a feed or a statement
  import, because migrating into it could duplicate them. `--allow-native-data` overrides it; read "Rollback" first.

## 6. Parity (must pass before the swap)

```
python -m finance_agent.native.rawmigrate parity --plan-file plan.json
```

Exit 0 only if, for every account and month, the source and the ledger agree on **the number of rows, the sum of signed cents and an
order-independent checksum of (day, signed cents, currency)**, no ledger account outside the plan holds migrated rows, and the **monthly totals
the wrapper's own cashflow pipeline shows** (income, spending, invested, transfers and row count per month, with your category rules) are equal
computed from the source and from the ledger. The report prints counts and sums per month, opaque account labels and statuses
(`missing_in_ledger`, `extra_in_ledger`, `count`, `sum`, `checksum`): never a description, an id or a single movement. A difference is never
"fixed" by editing the ledger, which is append-only: find the cause (a source that changed after the run is the usual one) and, if needed,
restore the source and start again on a clean scratch. Do not continue until it passes.
Category-level splits are not compared: the ledger keeps the bank's wording and the table the workflow's, so descriptions are blanked on both
sides of the wrapper-totals check (income, spending, row count, the cross-source dedupe and the transfer pairing are compared).

## 7. Switch the sync source (the ledger side of cutover phases 3 to 6)

1. Adopt the existing bank session as `finance-cutover.md` phase 3 says: the account uids of an adopted session equal the workflow's, and the
   migration registered the workflow's bank-account ids as aliases of the ledger account (`rawswitch maps`). If a **new** consent or a different provider
   is used, the uids differ: confirm each pairing with `rawswitch map` (see `finance-provider-switch.md`) BEFORE the first sync, or give `number_file`
   at step 3. Without either, the sync would open a second ledger account for the same bank account.
2. The migrated history counts as the feed's high water mark, so the first native download starts a week before the last migrated day, not three
   months back. Run `sync --dry-run`, then the real sync (the call budget of phase 4 applies).
3. Read the merge picture: `python -m finance_agent.native.rawswitch overlap --person P --from-provider migration:<workflow provider> --to-provider <provider id> --since <date>`.
   Expect the overlap days in "both" and the days after the last migrated one in "only new". Anything the ledger could not decide waits for you
   (the app shows the pairs side by side); until answered it is not written, and the report says so.
4. Add the person to `FINANCE_NATIVE_USERS` (per person, all or nothing) only after `finance-history-import.md` parity passed, and schedule the native
   sync (`finance-cron.md`). Parallel run: at least two sync cycles and one month end with the workflow **paused, not deleted**.

## 8. Rollback (any time before step 9)

Set the person back to wrapper mode (remove them from `FINANCE_NATIVE_USERS`), re-activate the workflows, extend the workflow's download window
once so it covers the gap, and, for movements that exist only in the ledger, export them in the workflow's shape with the "imported" flag cleared
(the owner's export, SPEC §925 R7). The ledger and its migration stay as they are, **append-only**. Do not re-run the migration after the native
feed has written to an account: the tool refuses it (`account_has_native_data`) because the texts of the two sources can differ and the rows could
duplicate. A later return to native continues from the ledger as it is: the next sync starts a week before its high water mark.

## 9. Close

Only after one consent renewal and one month end have been proven natively: leave the workflows paused, keep the backup copy at least 60 days,
and only then decide on removing anything yourself.

## Key handling (procedure; nothing here is run for you)

* **Generate** on the machine that will read it, never on a shared terminal, outside any repository:
  `python -m finance_agent.native.rawcrypto genkey --out /path/outside/the/repo/finance_raw.key` (creates the file with mode 0600, one line of
  base64 for 32 random bytes, and refuses to overwrite an existing one).
* **Store**: put the whole file in the password manager (secure note or attachment) *and* in a second place that does not depend on this server (an
  offline medium in a different location). Back it up in the same restore set as the database dumps, but never in the same *copy* as them if that
  copy is off-site: the dump alone must not be enough to read the payloads.
* **Mount** read-only into finance-agent, set `FINANCE_RAW_KEY_FILE`. The server refuses a world-readable file.
* **Verify** a restore once: with the file from the second copy, `rawmigrate check` prints "ledger key readable".
* **What losing it means**: the payloads (counterparty names, account numbers, free text, the original JSON) become unreadable. The neutral
  columns (day, amount, currency, description) and the dedup still work, because the account hashes use a salt stored in the database, not the key.
* **Rotation**: not supported in place yet. The key wraps each person's data key, and the append-only rules of the database refuse an update of
  the wrapped key; a rewrap tool belongs to a later phase (C8). Until then do not improvise: if the file is exposed, restrict access, keep the
  original in place and ask for the rewrap procedure before changing anything.

## 10. Manually valued assets («Beni») from the wrapper

The importers above cover the bank feed and the investment activities. The properties, vehicles and collectibles a person keeps in the wrapper are
a third family: in native mode the Beni screens read ERI's own asset tables, which start empty. One command moves them (off unless
`FINANCE_ASSETS_ENABLED` and `FINANCE_NATIVE_ENABLED` are on; read-only on the wrapper; counts and opaque handles only):

```
python -m finance_agent.assets.wf_migrate preview --person P [--review-file review.json] [--category-map map.json]
python -m finance_agent.assets.wf_migrate commit  --person P --expect-assets N --expect-valuations M --revert-file revert.json [--category-map map.json]
python -m finance_agent.assets.wf_migrate verify  --person P [--category-map map.json]
python -m finance_agent.assets.wf_migrate revert  --person P --revert-file revert.json [--apply]
```

`preview` is the default and writes nothing; `commit` refuses unless the two numbers are the preview's. Running it twice adds nothing, an asset already
there is never overwritten, and a killed run is resumed by running the same command. Each asset carries `attributes.migration` and each value
`source = import:wrapper-migration-20261228`; the asset is ERI's own (it is not a wrapper sidecar). A quote in a currency other than the asset's is
refused, never converted. Wrapper collectibles map to `collection`; `--review-file` lists them (mode 0600) so the person can answer with a category map.
Investments and assets with no value are counted and left alone; liabilities have their own command (next section). `verify` prints MATCH or MISMATCH per check (never an amount). `revert`
is a dry run unless `--apply` and keeps anything edited, linked or not created by the migration.

### Liabilities (mortgages, loans)

A native liability is an account of kind `loan` plus a terms row. The wrapper keeps only the latest residual principal of a loan, so that is all
`wf_liability` carries over (residual, its day, the currency); rate, instalment, maturity and the link to a property stay empty for the person to type.

```
python -m finance_agent.assets.wf_liability preview --person P
python -m finance_agent.assets.wf_liability commit  --person P --expect-liabilities N --revert-file revert.json
python -m finance_agent.assets.wf_liability verify  --person P
python -m finance_agent.assets.wf_liability revert  --person P --revert-file revert.json [--apply]
```

Same rules as the assets command: preview is the default, commit needs the preview's number and writes the revert list first, a rerun adds nothing,
an existing account is never overwritten, the wrapper id is never stored. The balance is stored as a negative number (a debt). `revert` switches the
migrated accounts off (the store cannot delete an account); a full rollback is the dump taken before the run.

### A loan shared between two people, and loan insurance

The native model keeps one `loan` account per person: a loan owed by two people is recorded as one account for each, holding that person's share
(for an equal split, half the balance and half the instalment each). The operator creates a person's loan account, without going through the app:

```
python -m finance_agent.native.accounts_cli loan create --person P --name "Example Home Loan" --opening-balance 1000.00 [--currency EUR] [--dry-run]
```

It applies unless `--dry-run`, runs the same checks and builds the same account id as the app's `account_create` with kind `loan`, so repeating it
changes nothing. The opening balance is the amount still owed; it is stored negative whatever sign is typed. One audit line is written (operation and
account id, never an amount). The output lists ids and counts only. Fill the terms afterwards with `accounts_cli terms`.

Loan insurance is optional and kept apart from principal and interest: a short list of monthly amounts, each in force from a date until the next one.
Set it with the `insurance` key of `asset_liability_terms` (an empty list clears it) or, for the operator, in the `terms` plan file:

```
{"instalment": 400.00, "instalment_every": "month",
 "insurance": [{"from": "2020-01-01", "monthly": 15.00}, {"from": "2026-03-21", "monthly": 18.00}]}
```

`terms` fills the insurance only while the loan has none. The liability read shows `insurance_monthly` (the amount in force today) and `insurance_steps`
next to the instalment. The forecast and the spendable plan count the instalment plus the insurance in force at the next due date as the monthly outflow,
and the spendable debt rows carry `insurance_cents` separately; the payoff projection keeps using the instalment alone, because insurance does not repay
principal. The steps live in the new table `finance.liability_insurance` (`schema_liability_insurance.sql`, additive and idempotent, applied by the assets
and goals stores; rollback `schema_liability_insurance_rollback.sql`). A server without the table behaves as before.

## Readable account names and institutions

Imported accounts can arrive with a placeholder name and no institution. The person edits both in the app (`account_update`, fields
`name` and `institution`). For a batch the operator uses `python -m finance_agent.native.accounts_cli list|set --person NAME
[--account ID --name N --institution I] [--apply]`: a dry run unless `--apply`, a name is replaced only while it is a placeholder
(`Account`, `Conto`, ...) and an institution only while empty, unless `--force-name` / `--force-institution`. The Accounts and Net worth
screens (web and app) group accounts by institution, biggest first, and show each account's type.

Batch set-up of names, joint/card flags and a rental account: `accounts_cli plan --person NAME --plan-file F.json --revert-file R.json [--apply]`
(file shape in the module docstring; the previous values are written to the revert file before the first write; `revert --apply` restores
them). The account lists show `shared`, `card` and `rental` badges (`tags` of the accounts read).
