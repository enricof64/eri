# ERI Finance: changing the bank-data provider without breaking the ledger

SPEC §925.2 rule 6. Applies to the encrypted raw ledger (`FINANCE_RAW_ENABLED`). Nothing here deletes or rewrites a stored row: the ledger is
append-only, and a switch only adds sightings and records.

## What makes a switch safe

- **A transaction's identity does not depend on the provider.** The fingerprint hashes the *ledger account*, the booking day, the signed amount,
  the currency and a normalised description (accents, case, dates, card fragments, long digit runs and "pending" markers removed). Identical
  legitimate twins on one day are counted (`occurrence`), never collapsed. A provider's own transaction id is kept on the sighting as an alias; it
  is trusted for matching only when the provider promises it is stable (ids that change on a re-link are not).
- **A ledger account is a salted hash (`account_ref`), not a provider id.** Several provider accounts, of the same provider (a re-link issues new
  ids) or of different ones, can map to ONE ledger account. Resolution order: (1) a mapping the person confirmed, (2) the hash of the account's
  full number when the provider exposes it (the same number gives the same ref with any provider), (3) a ref derived from ERI's own account id,
  which bridges nothing.
- **Tolerance.** Same account, same signed amount (never fuzzy), booking or value date within 3 days, similar description: a similarity of 0.90 or
  more with a single candidate merges, 0.60 to 0.90 or several candidates **asks the person**, below 0.60 is a new record. A merge never happens
  on a day the incoming batch itself spans but does not list.
- **Hand-off.** History migrated from the workflow feed counts as the feed's high water mark: the first native download starts a week before the
  last migrated day, not three months back.

## Procedure

1. **Link the new provider** (consent) for the same bank. The old provider keeps working until the end of the procedure.
2. **Map every account.** If the new provider exposes the full account number, nothing to do (same ref). Otherwise list the ledger accounts and
   confirm each pairing:
   `python -m finance_agent.native.rawswitch maps --person P` then
   `python -m finance_agent.native.rawswitch map --person P --provider <provider-id> --uid <provider account id> --account-ref ar1_...`.
   A mapping is never re-pointed (`conflict` is refused): a wrong one cannot be silently corrected, ask for help before forcing anything.
   Not sure which account is which? `rawmap.suggest` ranks the ledger accounts by how much of the new account's rows they already hold
   (same day, amount, currency); it only proposes.
3. **Overlap.** Run the normal sync once with both providers connected. The first pass of the new provider covers a window that overlaps the old
   history; the dedup adds a second sighting to each record already there and creates a record only for what is not. `rawswitch.switch_provider`
   (library call) does the same with a read-only plan first (`dry_run=True`, the default) and returns the merge report.
4. **Read the merge report**, or later, from the ledger: `python -m finance_agent.native.rawswitch overlap --person P --from-provider <old>
   --to-provider <new> --since YYYY-MM-DD`. Per account (opaque label) it prints how many records only the old provider saw, only the new one
   saw, and both. Expect "both" to dominate the overlap window and "only new" to be the days after the old provider stopped.
5. **Answer the doubtful pairs** (the app shows them side by side). Until answered they are not written and the report says `waiting`.
6. **Switch off the old provider's sync** only when the report is complete (nothing waiting, nothing refused) and one more normal sync with
   the new provider alone adds no duplicates. Keep the old connection record for the history of its sightings.

## Re-linking a bank (same provider, new consent)

The provider issues new account ids. Confirm the mapping from each new id to the existing ref (step 2) *before* the first sync, or rely on the
full number. Without either, the sync would create a second ledger account for the same bank account; the ledger still holds everything, but the
two halves have to be reconciled by mapping and a new overlap pass.

## What a report contains

Counts, tier names and an opaque 8-character label per account. Never an amount, a description, an account number, a provider id or a ref.
