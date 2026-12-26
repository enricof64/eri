# ERI Finance: where we are and what comes next (consolidation plan)

Status: plan, documentation only (2026-12-22). All figures in this page are invented.
This page is an **index and a sequencing plan**, not a new design. The contracts live in the
specs (`docs/brain-assist/spec/09xx-finance-*.md`) and the designs (`docs/design/2026-12-finance-*.md`);
phase names (R1-R7, P1, B2-B5, C8, C9, A1-A6, slices 1-9) are the ones those documents already use, and
this page adds no second numbering. External services are described by role, never by name.

## 1. Verdict

ERI Finance is not at its start. The native mode (own `finance` schema, bank feeds, statement import,
call budget, raw ledger R1-R3, per-person source switch, household view and split, assets, participations,
agent surface) is specified **and largely implemented** in the server service (`integrations/*/server/finance_agent/`,
modules under `native/` and `view/`), behind default-off flags, with brain-assist providing approval cards and agent tools.
So the "slice 1: raw ledger plus accounts schema, repository, routes" of the original brief **already exists**
(`native/schema.sql`, `schema_raw.sql`, `store.py`, `rawledger.py`, `rawsync.py`, `view/writes.py`).
Re-building it would duplicate it, and it lives in the finance service, not in brain-assist or the Brain API.
What remains is closing the loop between the ledger and the derived tables, the owner-facing export, the apps,
and the cutover of the operator's own setup.

## 2. What is built (by spec section)

| Area | Spec | State (from the specs' own status sections) |
|---|---|---|
| Read contract, web Today/Portfolio/Budget | 900, 902, 903 | built |
| Native store, bank-feed adapters, sync job | 904, 910, 933 | built; one adapter never run against its live service |
| Statement import (CSV/OFX/QIF, header guess) | 916 | built |
| Writes from apps behind a phone approval card | 919 | built (web Data tab); `FINANCE_WRITES_ENABLED` off by default |
| Call budget, session adoption, cutover runbook | 932 | built |
| Per-person source switch (wrapper or native) | 924, 937 | built (`person_setting`) |
| Raw ledger R1 (dedup engine), R2 (schema, encryption, `RawSink`), R3 (bank feed as dual write) | 925 | built, flag off |
| Statement files through the ledger: preview and commit (R4) | 925 | built (slice R4), flag off |
| History import and parity report | 934 | built (library, tests with invented rows); no HTTP route, no ledger sightings |
| Native-to-wrapper feed (wrapper stays alive without host workflows) | 935 | built, flag off |
| Agent surface (status, link, import, sync-now tools; attachment bridge) | 936 | built |
| Household view and consent; split rules and settle-up | 917, 918, 920, 921, 923 | built server and web; apps not started |
| Assets (Beni), valuation providers, links to Projects | 922 | server and web built (phases 1-8), apps (phase 9) not started |
| Participations and companies | 926 | server and web built (A1-A5), apps (A6) not started |
| Native portfolio engine, budget, transfers, subscriptions | 942, 943 | specified; check each section's status before starting |
| Kotlin core and screens | 905-908 | read screens built; later screens follow the server slices |

## 3. Decisions already taken (do not re-ask)

- D1: a family wealth view is wanted; it is opt-in per person and revocable (§917). Either the group/space already
  used by the Brain or a directly connected wrapper instance can feed it.
- D3: a dormant joint account with no flow is archived, never re-authorised.
- D4: family net worth can be turned on by each person; one person's spending categories are **never** visible to the other.
- Vision: first a viewer over what exists (neutral per-provider adapters), then a native engine that can replace it;
  both may coexist, chosen per person on the Finance screen (§924), not in global settings.
- Assets: manual values first; automatic valuations only through adapters where the installer supplies their own
  account, every estimate pending until the person approves it (§922). Participations: only the person's or
  household's share counts in totals (§926).
- Raw ledger: always kept, provider-neutral, append-only, full export always available, no lock-in (§925).
- Owner choices recorded in §943.16 (all four recommended defaults accepted) and the 13/12 round (all recommendations accepted).

## 4. Data model (as specified; read the spec for columns)

- **Raw ledger** (§925): `raw_transaction` (one record per real transaction) and `raw_source` (one row per sighting,
  encrypted original payload), plus `raw_batch`, `raw_fingerprint`, `raw_match_decision`, `account_ref_map`, and a
  state view. Append-only enforced by database triggers; deletion only through a purge job with an audit row.
- **Accounts and derived layer** (§904, §925.1): accounts, connections, `finance.transaction` (to gain `raw_id` and
  `normaliser_version`), categories and rules (read-time), links, splits. Derived rows can be rebuilt; the person's
  category, notes, links and splits survive a rebuild.
- **Holdings and valuations**: instruments, activities, lots, daily positions and snapshots (§942, derived);
  assets with owners and shares, valuations (declared or estimate, `accepted` flag), liabilities (§922); entities and
  stakes (§926).
- **Multi-currency**: every amount carries its currency; totals are computed in the person's reporting currency from
  dated FX rates; a missing rate or price yields a status (`carried`, `missing`), never zero and never a guess; mixed
  currencies are never summed or paired silently (§942.5, fix already in the importer).

## 5. Privacy and authorisation (what the code does, not a new model)

- **Identity**: finance routes are person-token only (signed header), hidden from the public API document; a body never
  names another person (`extra=forbid`). Another person's ledger or account answers 404, never 403.
- **Person view versus family view** (§917): the household sees only per-person **totals** and **joint accounts**.
  The model has no field for an own account, a movement, a category or a merchant, so no screen can show them.
  A joint account counts once, and only when every holder opted in. Co-owned assets count each owner's share, only
  for owners who consented (§922.3).
- **Spaces**: assets link to Projects through the same link-kind mechanism the Brain's spaces use
  (`brain_core/scopes/spaces.py`); a link is read as name and category only. A spaces-restricted or unrestricted
  token, a secretary or a channel token cannot issue finance writes (§936).
- **Writes**: every write from the apps or an agent is a phone approval card, rate limited per person; the agent turn
  ends with a sentence saying nothing was done yet.
- **Raw data**: payload encrypted per person (host key file; no key, no start); never in a log, push, error,
  telemetry, search index, agent output or outbound call; agent tools return counts and date ranges only; full
  export is for the owner's own session, never through the agent (§925.1).
- **Files and Brain**: the Files module (`docs/dev/eri-files.md`) uses the same per-person and per-space checks;
  finance documents attached to an asset are references to Files, not copies.

## 6. Integration points

- **Brain/agent tools**: §936 (bank side), §937 (configuring agent, prompt budget), §922.8 and §926.4 (assets, entities).
  The Finance agent preset has a hard prompt size cap; new tools must fit it or move text out.
- **Import paths**: bank feeds (neutral `BankFeedProvider` interface; the installer picks their own provider); statement
  files (§916, to go through the ledger in R4); chat attachments via the attachment bridge (§936.2); owner mailbox
  intake for order and statement forwarding (§858 flow, outside the ledger until R4); the `rawdb` read-only connector
  for an operator's legacy table (§925, §934); the `eri.finance.raw/v1` exchange format (R7).
- **Wrapper versus native**: wrapper reads a third-party portfolio manager through an adapter; native replaces it
  per person. The native-to-wrapper feed (§935) keeps wrapper mode alive without any host workflow. Wrapper mode keeps no
  raw copy. Switch is one reversible row; nothing is copied or deleted.

## 7. Remaining slices, in order (existing phase names)

Each is one branch, one PR, flag off, contract regenerated, tests with invented data, CI green.

1. **R4, preview and commit; statements through the ledger.** `POST .../raw/import/preview` (read-only plan: N present,
   M new, K doubtful) and `.../commit` applying exactly that plan in one transaction. *Acceptance*: preview counts equal
   commit counts; the same file twice changes nothing; two legitimately identical same-day transactions are counted
   (a file with two matches two, with one adds nothing); a doubtful pair is decided once and remembered; no path deletes;
   another person's ledger is 404; planted marker strings never appear in any response, log or push except the owner export.
2. **C8-a, derive `finance.transaction` from the ledger** (`raw_id`, `normaliser_version`, pure idempotent `normalise`).
   *Acceptance*: normalising twice equals once; a full rebuild reproduces the table; a correction, link and split survive;
   re-normalisation is a dry-run diff applied on request; golden vectors for pending to booked and change of provider.
3. **R7, owner export and exchange format.** `GET .../raw/export?format=ndjson|csv` (own session only, audited) and
   `docs/operate/finance-raw-exchange.md`. *Acceptance*: export then import into an empty ledger yields identical records;
   the agent has no route to it; an `audit` row exists per export.
4. **R5, ledger history from a legacy table and parity.** Feed §934's importer through `RawSink`; parity per account,
   per month to the cent. *Acceptance*: pass = zero missing, zero extra, sums equal, tolerated differences signed off.
5. **P1, second provider hardening.** `account_ref` bridge on provider change, reconcile mode with preview, resumable
   monthly backfill, gaps as health lines, persisting `account_ref` at link time to save one call per sync (§925.7 limit 1).
6. **C8-b, purge and re-normalisation jobs; C9, Kotlin core and screens** (English and Italian strings) for Data, Beni and
   Household; **assets phase 9 and participations A6** (apps).
7. **Native portfolio and budget** (§942, §943), in the order their own phase lists give.

The operator's own cutover (flip the person's source, switch off the old download automations after a parity pass and
at least 60 days of fallback) is an operator action, not a PR (§925.3, §932).

## 8. Questions for the owner (max 5, each with a recommendation)

1. **Next slice after this plan.** Recommend **R4** (preview/commit), because the contract (§925.2 rule 7) is already
   complete and it makes the statement path safe before any cutover.
2. **Where budgets live (D2).** Recommend: ERI owns only shared envelopes and split rules; personal budgets stay with the
   wrapper provider in wrapper mode and with the native budget (§943) in native mode, shown on one screen.
3. **Split method for shared expenses (D5).** Recommend default 50/50, then proportional to income, then per category
   (§920), phase "Household" only.
4. **Where the code lives.** The finance service sits under the integrations folder, which carries a provider name in its
   path. Recommend a neutral rename of the folder in a dedicated mechanical PR before more public work, so docs can cite
   stable neutral paths.
5. **Payload encryption and retention (§925.5).** Recommend: encryption mandatory with a refusing-to-start key file,
   all-or-nothing source per person for the operator's cutover, retention forever with opt-in payload purge. Confirm they
   count as settled (the 13/12 round accepted the recommendations; the open-decision list was not edited).

## 9. Out of scope here

Tax **returns and filings**, bookkeeping/VAT/payroll (Team editions), pending movements in totals, webhooks, any write into a legacy table. (The tax *estimate* of ERI Fiscale, which projects what a person will owe, is built since: see `eri-finance-cashflow.md` and `eri-finance-engine.md`; it never files anything.)
