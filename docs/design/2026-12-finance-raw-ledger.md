# Finance data source and the raw ledger: wrapper or native per person, and a provider-neutral copy of every transaction (2026-12-13)

Status: design only, nothing built. Builds on SPEC §904 (native store and bank feeds), §910 (Powens), §916 (statement import), §917/§920 (household), §919 (approved writes) and `2026-12-finance-evolution.md` §17 (two modes, one contract). Specified by SPEC §924 (the choice) and §925 (the raw ledger).
All identifiers, banks, amounts and names are invented (`alice`, «Example Bank», `prov-1`); the operator's current flow is described as an anonymous example, not as data.

## 1. Why, and the principle

Today the native mode of §904 writes straight into `finance.transaction`, which keeps only a neutral projection of what the bank sent: the provider's own payload is thrown away, the way a bank's data is normalised cannot be redone, and which mode a person uses is an operator environment variable. Three owner decisions follow:

- **B. The choice of the data source is part of Finance**, per person: «use a wrapper» (an external manager, today Wealthfolio) or «native system» (ERI replaces it completely).
- **C. In native mode ERI always keeps a raw, provider-neutral copy of every downloaded transaction**, append-only, from which the rest (accounts, categories, rules, budget, links to assets) is derived and can be derived again.
- **No lock-in**: the person can always export the whole raw ledger in documented formats and move to another provider.

Principle: **raw is the source of truth, everything else is a view that can be rebuilt.** Raw is written once and never edited; the person's own decisions (a corrected category, a link to an asset, a split) live in their own tables and survive any rebuild.

## 2. Today's flow (anonymous example of the operator's set-up)

An automation downloads the bank's data through an open-banking provider and writes a raw table: `provider`, `bank_name`, the provider's account id, the id of the account in the external manager, `transaction_id`, `date`, `amount`, `currency`, `description`, `raw_json`, `imported_at`, and flags for «already imported» and the manager's activity id. It deduplicates on `(provider, transaction_id)`. A second automation imports the not-yet-imported rows into the external manager. §925 turns this table into an *import source* (section 7) and then replaces both automations.

## 3. B. Choosing the data source

### 3.1 The screen

It is a screen **of Finance**, shown on first use and reachable from the Finance setup entry, **not a row in the global settings**. Two cards:

| Card | Text (en; it translated in the catalogues) | What it does |
|---|---|---|
| **Use a wrapper** | «Keep using an app you already have. ERI reads it and can add what it lacks.» Lists the **installed wrapper adapters** by their own display name; today one, **Wealthfolio**. | the person connects it (the existing connector flow); ERI reads through the adapter and writes only behind the approval card (§919, §879) |
| **Native system** | «ERI keeps your accounts, movements and goals itself and replaces the external app completely.» | the person links banks or imports files (§904/§916); the raw ledger (§6) is created empty |

Each card ends with a **capability line** read from the contract's `capabilities` of that mode (§900), so the person sees what they gain and lose before choosing: native, today, has no positions with prices, lots, per-period movers, regions/sectors (§904); the wrapper has no raw ledger, household split of §920 or assets of §922 beyond what its adapter declares. A person who chooses native while still holding investment accounts in the wrapper is warned, in words, that those accounts stay visible only while the wrapper is connected (section 5).

### 3.2 Wrapper adapters are neutral

`finance_agent/wrappers/` gets a registry like `native/providers.py`: `WrapperAdapter {id, display_name, capabilities, connect(), health(), read-side methods = the existing read interface, export(), import_package()}` (the last two optional, declared in `capabilities`). Wealthfolio is the first and today's `ReadOnlyWealthfolio` plus the write path of §879 are its implementation. **The community can add adapters** (another manager) by implementing the interface; the screen lists what is installed, nothing is hard-coded in a screen, no adapter ships enabled. Names of products appear only as the adapter's own `display_name`.

### 3.3 Where the choice lives and how it is read

`finance.person_setting {person PK, source (wrapper|native), wrapper_adapter text null, chosen_at, previous_source null, state (active|preparing|failed), note}`.

Resolution order, evaluated **on every request** for the calling person:

1. `FINANCE_NATIVE_ENABLED` off → `wrapper` for everybody (master kill switch; the choice screen hides the native card).
2. A row in `person_setting` → its `source`.
3. No row: the **bootstrap** — `FINANCE_NATIVE_USERS` (a listed person, or `*`) → `native`; no wrapper connector → `native`; otherwise `wrapper` (exactly today's `mode_for`).

`FINANCE_NATIVE_USERS` is therefore **deprecated and only seeds people who have no stored choice yet**: once a person has a row the variable is ignored for them, a one-line startup log names the deprecation, and the operator documentation (`docs/operate/finance-native.md`) says so. Nothing breaks for an installation that keeps using the variable.

**Cache and invalidation.** The mode is read from the store with an in-process cache keyed by person: TTL 10 s (a hard ceiling for staleness in any worker), explicit invalidation by the process that writes the setting, and a PostgreSQL `LISTEN/NOTIFY` on channel `finance_setting` so other workers drop the entry at once (the TTL still guards a missed notification). A store that is down: the last cached value if any, else the bootstrap result; a person who resolves to `native` with the store down gets 503 as today and the wrapper people are never affected. The setting is **never** cached by a client: apps read `/status` (`mode`) at each start and after a switch.

## 4. What changes between the modes (per person)

| | wrapper | native |
|---|---|---|
| Accounts, movements | read from the adapter | the `finance` schema, fed by the raw ledger |
| Bank feed | the operator's own automation, or the adapter's | the installer's provider (§904, §910) into the raw ledger |
| Raw copy | none by ERI | always (§925) |
| Assets, household split, entities | sidecar (§922) | native tables |
| Writes | behind the approval card to the adapter | to the native store behind the same card |
| Export | adapter's own + package of the sidecar | complete raw + package (section 5) |

The household view (§917), consent and splits (§920) are unchanged by a switch: sharing opt-in persists, figures are recomputed from the active source at the next read, and the shared snapshot is rebuilt, never merged from two sources.

## 5. Switching, both ways, without losing data

A switch is **copy, verify, then flip**, never move; the source being left is not modified or deleted.

**The exchange package** (`eri.finance.export/v1`, a zip of NDJSON files plus a manifest with counts and checksums): accounts, transactions (normalised), the raw ledger (`eri.finance.raw/v1`, section 8), category rules, corrections, goals, assets and valuations, links, entities and register rows (members' own only), settings. It is the same file for export, backup and for moving between modes or providers.

**Wrapper → native**
1. *Preflight* (read only): the screen reports what would be copied (accounts, how many movements, from when) and what **cannot** be (positions, lots, prices: native does not hold them yet), with counts.
2. *Copy*: accounts and movements are imported through the importer path (fingerprint dedup, so repeating it is harmless) as a raw batch of kind `migration`, with provenance `wrapper:<adapter>`; the raw rows have no provider payload and say so (`payload` null, `provenance=reconstructed`).
3. *Verify*: per account count, sum and date range, native against wrapper; the report must be clean (or list each difference and who accepted it) before the button «Switch» is enabled.
4. *Flip*: `person_setting.source='native'`, an approved write (§919: `finance_source_switch`, frozen arguments, the person confirms on the card; the agent can explain the choice but has no tool to flip it).
5. The wrapper stays connected for what native lacks; nothing in it is touched.

**Native → wrapper**
1. The package is generated and kept (download offered).
2. If the adapter declares `import_package`, the accounts and movements it can hold are written to it **behind the approval card**, with a «not carried» report (envelopes, entities, split rules, assets the adapter has no kind for). If it does not, the package is the deliverable.
3. Flip. **Native data is kept, frozen and read-only**, not deleted; deleting it is a separate, explicit action. Switching back catches up: the raw ledger backfills from the provider window (§925.1) and normalises, so nothing downloaded in between is lost.

**Failure at any step** leaves the old source active (`state=failed` with a reason); a switch is repeatable and idempotent.

## 6. C. The raw ledger

### 6.1 What it is, and why dedup comes first

The ledger holds **one record per real-world transaction**, with **one or more sightings** of it (the same movement seen by a feed, by a second provider, by a statement file). Dedup is the central requirement and is designed before the schema: the schema below exists to make 6.3 enforceable by the database. **Append-only**: no row is ever updated or deleted by the application; what a later sighting adds is another `raw_source` row, never an edit. It is **per person** (who linked the bank or imported the file).

### 6.2 Schema

Additive migration (idempotent, `IF NOT EXISTS`, `PgStore.ensure_schema()`), vetted statements, bound parameters.

**`finance.raw_transaction`: the record** (neutral projection of its *first* sighting, immutable)

| Column | Type | Meaning |
|---|---|---|
| `id` | `bigserial PK` | |
| `person` | `text NOT NULL` | owner of the ledger |
| `account_ref` | `text NOT NULL` | **stable account identity** computed by the adapter (salted hash of the full account number, else confirmed mapping, 6.3.6); survives a re-link and a change of provider |
| `booked_at` | `date NOT NULL` | ISO date, canonicalised by the adapter |
| `value_at` | `date NULL` | |
| `amount` | `numeric(16,2) NOT NULL` | signed, outflows negative (the adapter converts the provider's sign semantics, documented per adapter) |
| `currency` | `char(3) NOT NULL` | |
| `description`, `counterparty` | `text NOT NULL DEFAULT ''` | as the first sighting gave them |
| `fp` | `text NOT NULL` | canonical fingerprint (6.3.2) |
| `fp_version` | `smallint NOT NULL` | |
| `occurrence` | `integer NOT NULL` | 1-based rank among records with the same `fp` |
| `first_batch_id` | `bigint NOT NULL` | |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` | |

`UNIQUE (person, account_ref, fp, occurrence)`: the database itself refuses a second «coffee #1», while «coffee #2» is legitimately a new record.

**`finance.raw_source`: the sightings** (provenance; many per record)

| Column | Type | Meaning |
|---|---|---|
| `id` | `bigserial PK` | |
| `raw_id` | `bigint NOT NULL` | → record |
| `person`, `account_ref` | `text` | denormalised for the key |
| `batch_id` | `bigint NOT NULL` | |
| `provider` | `text NOT NULL` | `enable_banking`, `powens`, `import:csv`, `import:ofx`, `import:qif`, `import:rawdb:<name>`, `migration:wrapper:<adapter>` |
| `institution` | `text NOT NULL DEFAULT ''` | |
| `connection_id`, `provider_account_uid` | `text NULL`, `text NOT NULL` | session-scoped, may change on re-link |
| `provider_txn_id` | `text NOT NULL` | the provider's id, or `derived:<sha256>` |
| `id_kind` | `text NOT NULL` | `provider` or `derived` |
| `status` | `text NOT NULL` | `pending` or `booked` |
| `payload` | `bytea NULL` | the **original provider object**, JSON, encrypted (6.6); null for reconstructed rows |
| `payload_sha256` | `text NOT NULL` | hash of the canonical JSON |
| `payload_redacted` | `text[] NOT NULL DEFAULT '{}'` | JSON paths replaced before storage |
| `source_meta` | `jsonb NOT NULL DEFAULT '{}'` | file hash and row number, **legacy** values of an imported table (section 10) |
| `adapter_version` | `text NOT NULL` | |
| `seen_at` | `timestamptz NOT NULL DEFAULT now()` | |

`UNIQUE (person, provider, account_ref, provider_txn_id, status, payload_sha256)`: the same sighting twice is a no-op; the same id with a **different** payload is a new revision of that sighting (the first is untouched). Companions: `finance.raw_batch {id, person, provider, kind (sync|backfill|file|rawdb_import|migration|preview), connection_id?, started_at, finished_at, window_from, window_to, cursor jsonb, fetched, matched, inserted, doubtful, state, error_class, file_sha256?}`; `finance.raw_match_decision {id, person, account_ref, incoming_key, raw_id, decision (same|different), decided_by, decided_at}` (a doubtful pair decided once is never asked again); `finance.raw_fingerprint {raw_id, fp_version, fp}` (extra versions after a canonicalisation change); `finance.account_ref_map {person, provider, provider_account_uid, account_ref, confirmed_by, confirmed_at}`.

Indices: the two uniques above; `(person, account_ref, booked_at)`; `(person, account_ref, fp)`; `(raw_id)`; `(batch_id)`; no index on free text. **Append-only at the database**: a trigger refuses `UPDATE`, and `DELETE` unless `finance.raw_purge = 'on'` is set in the transaction (only the purge job, 6.7); the application role has no statement that updates or deletes. The record's *state* (pending / booked / vanished) is **derived** from its sightings by a view, never stored.

### 6.3 Dedup (the requirement)

**6.3.1 One feed never downloads the same transaction twice.** Key: `(person, provider, account_ref, provider_txn_id)` through the `raw_source` unique, `ON CONFLICT DO NOTHING`. The key has no `connection_id` or `provider_account_uid`: a re-link after consent expiry (new session, maybe new ids) must not duplicate history. **Sync window with a safe overlap**: from `high_water − 7 days`, where `high_water` is the latest `booked_at` of the last batch that finished **completely** (a failed chunk never advances it, the cursor resumes), plus at least 14 days for accounts that return pending; re-fetching overlap is free because it is idempotent. Each adapter declares `id_stability` (`stable | session | none`): for `session` and `none` the id tier is skipped and the fingerprint tiers decide.

**6.3.2 Canonical fingerprint** `fp = sha256(fp_version | account_ref | booked_at | amount (signed, 2 dp) | currency | norm_desc)`. `norm_desc` (versioned): Unicode NFKD without accents, lower case, punctuation removed, whitespace collapsed, volatile tokens dropped (digit runs of six or more, `dd/mm` and `dd/mm/yyyy` dates, card-mask fragments, «pending»/«pre-authorisation» markers), cut at 80 characters. A change to the rules bumps `fp_version`; old records keep their fingerprints and gain a `raw_fingerprint` row for the new version, so comparisons use both and a change of format of dates or descriptions between two sources or two releases does not create doubles.

**6.3.3 Legitimate identical transactions** (two equal coffees the same day) are **counted, not collapsed**. Matching is **multiset**: for one group of identical keys the incoming source has `k` rows and the ledger `m` records; `min(k, m)` match one-to-one (the i-th with the i-th), `max(0, k − m)` are new, and are **doubtful** instead of new when the existing ones came from a feed whose window fully covers that day (the feed should have shown them). A file with two coffees against a ledger with one feed coffee asks; a file with two against a ledger with two matches silently; the same file twice matches everything.

**6.3.4 Rows without an id (statements, CSV/OFX/QIF, user history) and cross-source matching.** Tiers, in order, each incoming row consumed once and each record matched at most once per batch:
1. **Id**: same key as 6.3.1 → same record.
2. **Exact fingerprint** (multiset, 6.3.3).
3. **Controlled fuzzy**: same `account_ref`, **identical signed amount and currency**, date within a tolerance (default ±3 days) comparing the incoming date with the record's `booked_at` **and** `value_at`, and description similarity on `norm_desc` (token overlap with edit-distance tolerance). Score ≥ 0.90 with a single candidate → matched; 0.60–0.90, or several candidates → **doubtful**; below 0.60 → new. Amount is never fuzzy. Assignment is one-to-one, best score first.
A match adds a **sighting** to the existing record (provenance: the same row seen by several sources is **one record with several sources**), never a second row. A doubtful pair needs the person's `same | different`, stored in `raw_match_decision` and remembered.

**6.3.5 Pending → booked.** A pending movement is a sighting with `status=pending`; the booked one often has another id. The booked sighting is matched to the pending record by the provider's own link field if the adapter exposes one, else by tier 3 (amount equal, date within the pending window, description similar), and **joins the same record**; the record's derived state becomes `booked`. Pending sightings are ignored by normalisation and by every total. A pending movement that disappears from the feed and has no booked match after 14 days is shown as **vanished** (a `data_health` line, kept, never deleted).

**6.3.6 Change of provider on the same account** (for example Enable Banking to Powens). `account_ref` is the bridge: adapters that expose the full account number hash it the same way, so the new provider lands on the same `account_ref` automatically; adapters that do not (mask only) propose a mapping by institution, currency and mask in `account_ref_map` that the person **confirms**. The first batch on an account that already has history runs in **reconcile mode**: all rows go through tiers 2–3 against the existing records, the result is shown as a preview (6.4) and only then committed; the per-provider id map is simply the set of `raw_source` rows of each provider. Overlapping history is therefore matched, not duplicated, and the old provider's sightings stay.

### 6.4 Preview before any import, never a silent deletion

Every file import, `rawdb` import, first link on an account with history and wrapper→native copy is **two steps**: `POST …/raw/import/preview` (read-only: parses, runs 6.3, writes only a `kind=preview` batch with the plan, returns a plan id) answers **«N already present, M new, K doubtful»**, lists the doubtful pairs side by side, and the person decides them; `POST …/raw/import/commit` applies exactly that plan in one transaction (a plan older than 10 minutes or on a changed ledger is re-planned). **Idempotent**: running the same file again gives `N = all, M = 0, K = 0` and changes nothing. The ledger has **no delete path** in any of this: nothing is removed, replaced or hidden; a row that «should not be there» is marked by the person, in the derived layer, never erased from the ledger.

### 6.5 Idempotency summary

Same window downloaded twice: `inserted = 0`. Same file twice: refused by `file_sha256` at batch level and, if edited, absorbed by fingerprints. Same account, two providers: records match, sightings accumulate. A batch row is written even when nothing is new (it feeds `data_health` and gap detection).

Revisions: when a re-download carries the same key with another payload hash the new sighting is stored and the normaliser reads the **latest booked** one; if `amount`, `currency` or `booked_at` differ the derived row is flagged `needs_review` and an attention card says «the bank corrected N movements», never changing a figure silently; description-only changes apply.

### 6.6 Privacy and encryption of the payload

- The payload holds counterparty names, account numbers and free text: among the most sensitive data ERI stores.
- **Application-level encryption by default**: `payload` is AES-256-GCM with a per-person data key wrapped by a master key from a **host file** (`FINANCE_RAW_KEY_FILE`, mode 0600, created by the installer, in the backup set and never in the repository, database, log or image). Without the key file the raw ledger **refuses to start** (no silent plaintext). The neutral columns are in clear (they are also what `finance.transaction` holds, §904) because the normaliser, the dedup and parity checks query them.
- **Redaction before storage**: the person's **own** full account number inside the payload is cut to the last four characters (as §904 does for IBANs), the path recorded in `payload_redacted`; the only transformation of a payload, and a visible one. `account_ref` is computed **before** redaction, from the full number, and only the salted hash is kept. Counterparty identifiers stay (rules need them).
- Never in a log, push, error, telemetry, `ask_brain` index, agent output, valuation or any outbound call. The agent tools return **counts and date ranges**, never rows or payloads. Rows are read only for the owner; the household never sees them.
- The same dedicated `finance` owner role; `raw_*` tables are not readable by the read roles of other services.

### 6.7 Retention and erasure

Default: **keep forever** (about 1–2 KB a transaction). Optional `FINANCE_RAW_PAYLOAD_RETENTION_DAYS` (default 0 = never) nulls the **payload only** through the purge job (an `audit` row, neutral columns kept). The person may delete their whole ledger or one connection's sightings from the UI (approved write, purge job with the trigger switch, `audit` row); this also removes the derived rows with `raw_id`. Disconnecting a bank, an expired consent or switching to the wrapper deletes nothing.

## 7. Feeding the ledger (two ways, one funnel)

Every source goes through `RawSink.append(batch, rows)`, which runs the dedup of 6.3 and the preview of 6.4; nothing writes `finance.transaction` directly any more.

1. **Direct bank links**: the `BankFeedProvider` adapters of §904/§910 return neutral records **plus the original object**; the sync job (window = last day seen − 7 days; first pass per 7.1) writes a `sync` batch. Enable Banking and Powens are the first two; a new adapter must return the original object or it is not accepted.
2. **An existing raw database or a file**:
   - **ERI Raw Exchange v1** (`eri.finance.raw/v1`, NDJSON or CSV, section 8): the documented interchange. A conforming file is imported (`file` batch).
   - **`rawdb` connector**: a read-only connection (DSN in a host file, a read-only role) to a table or view plus a column mapping; read by cursor (`id` or `imported_at`), **never written to**, never creating objects in it. The operator's table is the first use (section 10). A mapping preset can be shared by the community.
   - **Statement files** (CSV/OFX/QIF, §916): the importer parses, then appends to the ledger with `provider=import:<format>`, `payload` = the parsed source line as an object plus the file hash, `id_kind=derived`.

A **new user** starts with an **empty ledger**: no table is filled until the first link or import, and the screens say «nothing downloaded yet» rather than showing zeros.

### 7.1 Backfill and gaps

- First link: ask the bank for as much as it gives (the window is read from the provider: often 90 days, up to 24 months with a long-history consent), in **monthly chunks**, resumable through the batch `cursor`, within the provider's rate limits; one bad chunk does not stop the others.
- Older history comes from files: statements imported later fill the gaps through the tiers of 6.3.4, after a preview.
- **Gap detection**: from the batch windows ERI computes uncovered ranges per account and puts a `data_health` line «no data between D1 and D2»; a re-link or a file closes it. Nothing here deletes: gaps are reported, vanished pending movements are flagged.

### 7.2 PSD2 consent that expires

The consent window is the bank's (read from the provider, `connection.consent_expires_at`). An expired consent **stops new downloads and touches nothing already stored**: the ledger, the derived rows and every screen keep working on what exists, with `consent_expiring`/`frozen_account` cards (§904). Re-linking creates a new `connection` and, thanks to `account_ref` (6.3.1), **continues the same ledger**; the job then backfills from `last day seen − 7 days`, so the days in between are recovered.

## 8. Export, exchange format, no lock-in

- **Always available to the person** (their own session only, never through the agent): `GET …/raw/export?format=ndjson|csv&from=&to=&provider=&account=` streams the decrypted ledger; the full package of section 5 includes it. Each export writes an `audit` row. Nothing is withheld for «a provider».
- **`eri.finance.raw/v1`** (stable, documented in `docs/operate/finance-raw-exchange.md` at implementation, versioned; optional fields only inside v1): one object per line with `provider, institution, account_ref, provider_account_uid, provider_txn_id, id_kind, booked_at, value_at, amount, currency, description, counterparty, payload (object|null), source_meta`; CSV has the same columns with `payload` as a JSON string. The same format is the **import** format (7.2), so moving ERI → another ERI or → a custom pipeline → back is one file.
- A person (or the operator) can also export **in the shape of the operator's table** (a CSV with the columns of section 2) so an external pipeline keeps working during a transition.

## 9. From raw to the rest: normalisation

`finance.transaction` is a **derived view** of the ledger. Additive: `raw_id bigint NULL` (unique where not null), `normaliser_version text`.

- **Pure function** `normalise(record, latest booked sighting, account, version) → Transaction` (counterparty extraction, transfer-pair hints, kind, fingerprint compatible with §904) in `finance_agent/native/normalise.py`; accounts come from `finance.account` matched on `account_ref`/`source_uid`, created on first sight (inactive until the person confirms the name and kind).
- **Idempotent upsert by `raw_id`**: normalising twice, or after a rule change, changes nothing that the person decided.
- **What is never overwritten by a rebuild**: the person's category correction, notes, links to assets (§922), split posts (§920), goals, envelopes. They key on the transaction `id`, and the `id` is stable because the upsert keys on `raw_id`.
- **Category rules are read-time** (`NULL` means «the rules decide», §904): changing a rule needs no rebuild at all.
- **Re-normalisation** is only needed when the *normaliser* improves: a job lists rows with `normaliser_version < current`, produces a **dry-run diff** («N rows would change: counterparty, kind»), and applies it only on request; rows with a person's edit keep those fields.
- A rebuild from scratch (new schema, lost derived tables) is `normalise` over the whole ledger and gives the same result (a test).

## 10. Migration plan for the operator (anonymous)

Goal: replace the two automations (download into the raw table; import into the external manager) with the native raw ledger, with **proof of parity** before anything is switched off. The operator's person keeps `source=wrapper` until step 7.

**Column map** (operator table → `raw_transaction`): `provider` → `provider`; `bank_name` → `institution`; provider account id → `provider_account_uid` (`account_ref` computed by the `rawdb` preset from the same id: a hash, since the table holds no full number); `transaction_id` → `provider_txn_id` (`id_kind=provider`; the `rawdb` rows enter as sightings with `provider` as in the table, so a later direct link by the same provider matches them by id, and by another provider by fingerprint); `date` → `booked_at`; `amount`, `currency`, `description` as is (sign checked per provider, section 6.2); `raw_json` → `payload` (redaction applied, then encrypted); the external manager's account id → `source_meta.legacy_account_ref` and the mapping `finance.account_alias(system, ref)`; `imported_at` → `source_meta.legacy_imported_at`; the «imported» flag and the manager's activity id → `source_meta.legacy_imported`, `source_meta.legacy_activity_id`. The old unique key `(provider, transaction_id)` is weaker than the new one; collisions across accounts are reported, not merged.

**Steps** (each is a separate, reviewable action):

1. **Prerequisites**: phases C1–C5 deployed, `FINANCE_NATIVE_ENABLED` on, key file created and **backed up**, the person's source still `wrapper`.
2. **Snapshot**: a dump of the operator's raw table and an export of the external manager, both kept (restic as for any database).
3. **Preview** of the `rawdb` import (6.4): «N already present, M new, K doubtful» per provider and account, min/max date, rows without `raw_json`, id collisions; nothing is written but the plan.
4. **One-time import** into the ledger (batch kind `rawdb_import`), (doubtful rows decided in the preview), then normalisation into the native store in **shadow** (the person is not yet native; nothing visible changes).
5. **Parity check** (a read-only report, repeatable): per account, rows, sum and date range native versus the old table, and versus the external manager's activities through the read adapter; per month sums to the cent; the bank's own closing balance against the derived balance. **Pass = zero missing, zero extra, sums equal; every tolerated difference is listed and signed off.**
6. **Parallel run** of at least two full sync cycles and one month end: the operator links the banks **natively** (Enable Banking, the adapter that already exists; a new consent with the same application, since consent belongs to a session) in **reconcile mode** (6.3.6) while the old automations still run; the same movement arriving from both is one record with two sources, and new movements are compared daily. Beware: two live consents consume the bank's daily access allowance; the native sync is scheduled at the lowest frequency that still passes the test.
7. **Cutover**: flip `person_setting.source` to `native` (approved write); **deactivate** (do not delete) the download automation and the import automation. If the person keeps investments in the wrapper, they stay readable there; mixed per-account sources are decision 2.
8. **Keep until parity is proven in production**: the old raw table (and its backups), the deactivated automations, the external manager's data, the dumps. Minimum 60 days **and** one full consent renewal and one month end on the native side; then, and only then, archive the old table (a dump, not a drop) and delete the automations in a separate, reviewed action.

**Rollback** (any time before step 8's end): set the source back to `wrapper` (instant, section 5); re-activate the two automations; the old download automation re-fetches a window, so for a gap longer than its window run it once with an extended range (dedup absorbs repeats); to push what only ERI downloaded into the old table, export the ledger **in the shape of the operator's table** (section 8) with the «imported» flag cleared and let the import automation pick it up. The ledger and the derived store are kept, never deleted by the rollback.

## 11. Alternatives considered and rejected

| Alternative | Why not |
|---|---|
| Setting in the global settings screen | the owner wants it where the person chooses how Finance works; the screen shows capabilities |
| Keep `FINANCE_NATIVE_USERS` only | operator-only, needs a restart, invisible to the person, cannot be switched back by them |
| Mixed per account in v1 | `CompositeSource` can do it, but the consent, household and parity story doubles; decision 2 |
| Store only the normalised row (today) | loses what the bank said; no rebuild, no lock-in-free export |
| Store the payload in clear in jsonb | the most sensitive text ERI holds, readable by any DB dump; encryption at application level is cheap here |
| Dedup key with `connection_id` | a re-link after consent expiry would duplicate the whole history |
| One row per delivery (a row per provider sighting) | the same movement from a feed and a file would be two rows; one record with several sources keeps counts true |
| Collapse identical same-day rows | two real coffees become one; multiset counting instead |
| Fuzzy on the amount | a wrong merge of two different payments is worse than a doubtful pair |
| Auto-resolve every doubtful pair | silent wrong merges; the person decides once and it is remembered |
| Update raw rows when the bank corrects one | destroys the evidence; a new sighting revision keeps both |
| Raw ledger also in wrapper mode | the wrapper already holds its own copy; a second one would diverge; revisit if people ask (non-goal here) |
| Import by running the operator's automation inside ERI | the point is to retire it; a read-only connector and a documented file format serve every installer |

## 12. Decisions for the owner

1. **Payload encryption**: mandatory, with a key file ERI refuses to start without (recommended, the loss of the key means the payloads — not the neutral columns — are lost, hence the backup rule), or optional with plaintext by default.
2. **Mixed sources for the operator's cutover**: all-or-nothing per person in v1, so a person keeping investments in the wrapper keeps the wrapper **as well** (recommended; native positions are a later phase), or a per-account source (native for bank accounts, wrapper for investments) before the operator cuts over.
3. **Retention**: keep the raw ledger forever with payload purge opt-in (recommended: no lock-in, small), or a default expiry of the payload after N years.

## 13. Phases (small PRs, in order; flags `FINANCE_NATIVE_ENABLED`, new `FINANCE_RAW_ENABLED`, default off; contract schema regenerated, tests, CI green)

The owner's order: **first make it work for the operator's own case** (ledger, dedup, the Enable Banking adapter that exists, the migration off the automations), **then Powens and the other open-banking providers** (each person picks the one they want), **then the rest**.

| # | Scope | Not included |
|---|---|---|
| R1 | Pure dedup engine: `norm_desc`, `fp`, occurrence, the three tiers, multiset matching, pending join, with golden vectors (no database) | schema |
| R2 | Schema (`raw_transaction`, `raw_source`, `raw_batch`, `raw_match_decision`, `raw_fingerprint`, `account_ref_map`, append-only trigger), key file, encryption, redaction, `RawSink` | any feed |
| R3 | Enable Banking returns the original object; sync writes the ledger with the safe window, pending, `high_water`; `finance.transaction` becomes derived (`raw_id`, `normaliser_version`, `normalise`), existing tests unchanged | other providers |
| R4 | Preview and commit API (`raw/import/preview|commit`), doubtful decisions, statement importer (CSV/OFX/QIF) through the ledger, `file_sha256` | UI beyond the API |
| R5 | `rawdb` connector (read-only) with the operator-table preset, column map, preview, parity report, shadow normalisation | the cutover itself (an operator action) |
| R6 | Minimal source switch for the operator: `finance.person_setting`, async `mode_for` with cache and invalidation, bootstrap from the env (B1) | the screen |
| R7 | Export (`raw/export`, `eri.finance.raw/v1`, NDJSON/CSV, operator-shaped CSV), documentation | |
| P1 | Powens returns the original object; `account_ref` by hash; reconcile mode on provider change; `account_ref_map` confirmation; chunked backfill and gap detection | |
| P2 | Provider registry lists the installer's choices; further adapters follow the same contract (id stability declared, original object required) | |
| B2 | Wrapper adapter registry, Wealthfolio as the first | other adapters |
| B3 | The choice screen (web), capability lines, approved write `finance_source_switch` | migration |
| B4 | Exchange package export and import, wrapper→native copy through the preview | native→wrapper write |
| B5 | Native→wrapper (`import_package` of the Wealthfolio adapter behind the card), frozen native data, catch-up | other adapters |
| C8 | Re-normalisation job with dry-run diff, purge job and audit | per-account mixed source (decision 2) |
| C9 | Kotlin core and app screens (choice, ledger status, preview with doubtful pairs, export), en+it strings | |

## 14. Tests expected

- **Privacy on the serialised JSON**: every route's response, every agent tool's result, every log line and push body is serialised and searched for the invented marker strings placed in a payload, a counterparty, an account number and a register label (none appears where it must not; the agent tools return counts only; the payload is absent from every response except the owner's export); another person's ledger returns 404; a store without the key file refuses to start; the redaction leaves the last four characters only.
- **Dedup** (golden vectors, invented): feed plus CSV over the same period (one record, two sources); the same file imported twice (all present, nothing added); two providers on one account (matched by fingerprint, `account_ref` mapped); two legitimately identical same-day transactions (two records, a file with two matches two, with one adds nothing); pending then booked with a new id (one record, derived state booked); date format and description change between files (same record; accent, case, volatile tokens); doubtful pair decided once and remembered; amount never fuzzy; preview counts equal commit counts; no path deletes a row.
- Append-only: `UPDATE` and `DELETE` fail at the database; the purge needs the switch; a second ingest of the same window inserts 0; a changed payload is a new sighting revision and the first row is untouched; an amount change flags `needs_review`.
- Re-link with a new `provider_account_uid` and the same `account_ref` adds nothing; session-scoped ids fall back to fingerprints.
- Normalisation: normalise twice equals once; a rebuild from raw reproduces the derived table; a person's category correction, link and split survive a re-normalisation; a rule change needs no rebuild.
- Mode: bootstrap equals today's `mode_for` for every case of the existing test; a stored choice wins over the variable; the cache expires at the TTL and a write invalidates at once; store down gives 503 only to native people.
- Migration: the column map on an invented table with collisions, missing `raw_json` and a sign convention; parity report detects one missing, one extra and one wrong sum.
- Schema applies twice; golden vectors for money-weighted return shared with the Kotlin `commonTest` where reused. All data invented.

## 15. Not included, on purpose

Pending (not yet booked) movements in the ledger; real-time webhooks; a second raw copy in wrapper mode; any write into the operator's raw table by ERI beyond the optional operator-shaped export file; automatic deletion of anything at cutover; positions, prices and lots in native; tax reports from the ledger; encryption of the neutral columns.
