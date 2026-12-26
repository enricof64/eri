# Memory quality: measure first, fix the base, then a small temporal and epistemic layer

Status: design, 2026-11-16. Implemented by the same series: the benchmark harness (`mem0-api/tests/bench/`), the read-only
history endpoint, the supersession report and the chain-flattening tool (dry-run only). Nothing here changes retrieval
ranking and no remediation has been run.

## Riepilogo in italiano

- **Stato misurato** (solo conteggi, nessun testo): le memorie non-giornale sono 9.898, di cui il 64% `superseded`. Il 62% delle
  `superseded` va a un sopravvissuto vivo direttamente, 2.441 righe (38%) formano **catene** (164 terminali distinti, profondità
  massima 18, 0 cicli, 1 sopravvissuto mancante, 1 collegamento fra due persone diverse). **Nessun codice segue `superseded_by`**
  (lo leggono solo i conteggi di `overview.py`): le catene sono brutte, non dannose.
- **Il 25/10** (1.492 righe) NON è la `full-consolidation`: è la scrittura da `mem0-ingest` con `fact_key` →
  `_supersede_by_fact_key` (traccia in giornale con `source_ui=system`, una riga per chiamata). Era il primo grosso ingest della
  seconda persona (circa 2.250 documenti distillati in 6 ore); chiavi di tipo anagrafico o di contatto, ripetute in molti
  documenti diversi, hanno ritirato i valori precedenti. Stesso percorso del 13/09 (2.465) e del 20/09 (922). Il tetto del old PR 363
  (`FULL_MAX_SUPERSEDED`) copre solo lo script settimanale, non questo.
- **Solo il 10% delle supersessioni sono lo stesso testo** (667 su 6.370): il resto sono valori o formulazioni diverse. La
  storia di un fatto non può quindi essere «una riga per cambio» senza guardare i testi.
- **Giornale gonfio**: 4.984 voci su 5.324 sono tracce di supersessione (1,16 MB). Regola proposta: tenere verbatim le voci
  mem0 `UPDATE`/`DELETE` (sono l'unica copia del testo riscritto sul posto), compattare le altre dopo N giorni. Da decidere.
- **Nessuna memoria è mai stata confermata** (`confirmed_at` assente ovunque) e solo 1 riga ha `provenance` registrata: il resto è
  dedotto. La coda «Da rivedere» oggi non ha segnale di «ultima verifica».
- **Piano**: misurare (benchmark sintetico, fatto), endpoint di storia in sola lettura (fatto), strumenti dry-run (fatti), poi
  decisioni del proprietario: appiattire le catene (conservando il puntatore originale), regola del giornale, scheda «è ancora
  vero?» con limiti di frequenza. Sforzo totale delle fasi non ancora fatte: circa 9 giorni.

---

## 1. Current state (what exists, with code references)

Primary user = A, second user = B in every count below. No memory text, no `fact_key` names, no ids.

| Piece | What it does | Where |
|---|---|---|
| Storage | one Postgres table `mem0_memories`, a jsonb `payload` per row; journal entries, sessions and memories share it (`payload.type`) | `mem0-api/mem0api/store.py` |
| Single-valued facts | `metadata.fact_key` declares a class of fact with ONE live value; a write with a key retires the other live rows of that key (tag `superseded` + `superseded_by` + `superseded_at`, a DATE) | `memories._supersede_by_fact_key` |
| Winner rule | newest `valid_from`, `created_at` as tie break, with a consensus rule for dated facts | `packages/brain_core/facts/supersede.py` (`vincitore`) |
| Trail | every supersession writes a journal entry tagged `supersession`, `source_ui=system` (`_log_supersession` → `_journal_write`) | `memories.py` |
| mem0 UPDATE/DELETE | `infer=True` writes can rewrite or delete a memory in place; the old text survives ONLY in a trail entry (`UPDATE: "…" → "…"`), and `valid_from` is reset | `memories.add_memory`, `update_memory`, `delete_memory` |
| Sweep | `POST /v1/memories/supersede-sweep`, `dry_run=true` by default | `facts.py` |
| Weekly consolidation | Sunday, LLM judges duplicate clusters, soft-supersedes, cap `FULL_MAX_SUPERSEDED` (200, §244); trail tagged `full-consolidation`, text cut at 2400 chars | `scripts/full-consolidation.py` |
| Nightly consolidation | yesterday's journal and sessions → new memories (`source_ui=consolidation`); does not itself supersede | `scripts/consolidate.py` |
| Monthly hygiene | report only; its decay branch is a soft `archived` tag since §244 | `scripts/memory-hygiene.py` |
| Provenance | `kind` in `stated/document/conversation/imported/derived/scenario/unknown`, recorded by new clients, INFERRED for older rows (`inferred: true`) | `provenance.py` (§166) |
| Confidence | a number on distilled rows only (9,090 rows), shown, not used in ranking | payload `confidence` |
| Conflicts | numbers in a memory that disagree with a document, only when both are retrieved together; stored in `conflicts` | `conflicts.py` |
| Review queue | «Da rivedere»: conflicts, unconfirmed chat/import facts; actions confirm / outdated / archive / use-document | `memory_review.py` |
| Retrieval | mem0 vector search, drops `superseded`/`archived`/trail rows, adds a recency boost (≤ 0.06, half-life 180 d) and the provenance weight (0.75 conflict … 1.12 confirmed) | `memories.search_memories`, `_recency_boost`, `provenance.weight` |
| `ask` | fans a query over memories, journal, documents (RAG: pgvector + full text, RRF, cross-encoder rerank), tasks, CRM; filters trails | `ask.py`, `eri-rag-api` |

What is missing: any benchmark of retrieval quality, any per-fact history, any «last verified» signal other than `confirmed_at`
(never set), any `last_access`.

## 2. Measured anomalies (read-only, 2026-11-16, counts only)

Total rows 15,541. Non-journal memories: A 6,643 (2,367 live), B 3,255 (1,169 live), a handful for shared/agent/work scopes.
Journal 5,324 rows, of which 4,984 are supersession trails (94%, 1.16 MB of 1.27 MB of journal text).

### 2.1 Supersessions by day (`superseded_at`, all paths)

6,370 rows are `superseded`, all with `superseded_by` and `superseded_at`. The big days: 2026-09-13 (2,465), 2026-10-25 (1,492),
2026-09-20 (922), 2026-11-08 (521), then days between 85 and 123 (Sundays: the weekly job), plus the first days after the
`fact_key` feature (26-27/07, 2/08, ~70-110 each). The large days are Sundays (the weekly job's day), but the biggest ones were not the weekly job.

### 2.2 The 25/10 path, explained

- **Not** `full-consolidation`: its own trail that day is the normal single entry (18 lines); the 1,439 other trail entries are
  `source_ui=system`, tag `supersession` only, one line each, all in the `fact_key` format (`regola:` marker).
- The path is `mem0-ingest` → `POST /v1/memories/` with a `fact_key` → `_supersede_by_fact_key` → `_log_supersession`.
  It runs on every ingest write, no cap, no report.
- Trigger (verified in the data, not in a change log: the repository history of `mem0-ingest/` for that window is a single
  squashed commit): on 2026-10-25 between 02:00 and 08:00 UTC about 2,250 documents of B were distilled for the first time
  (distill version `v4-factkey-reuse`, source Nextcloud). 1,436 of the 1,492 superseded rows are B's.
- 1,433 losers were superseded by 318 survivors written the same day, from DIFFERENT documents (same `fact_key`, same person).
  126 distinct keys. A handful of address/contact-type keys account for about a third. Those facts
  are repeated by many documents, so a bulk first ingest legitimately keeps one value and retires the rest.
- The same path explains 2026-09-13 (A's first ingest after the keys feature, 2,465) and 2026-09-20 (922), both v4 distillation.
- Not verified: what started the ingest of B's folder on that day (a connector set-up is the likely cause).

### 2.3 Restatements vs real changes

Only 667 of 6,370 superseded rows (10%) have a text byte-identical to the survivor (176 on 13/09, 153 on 25/10). The rest differ in
wording or value, so «same fact restated by another document» and «the value changed» cannot be told apart from the pointer alone. A
history view must show them as values in a list, flag textual duplicates, and never claim a «change».

### 2.4 Chains of supersession

`superseded_by` points to a survivor that is itself superseded for 2,441 rows (38%).

| Depth (hops to a live row) | Rows |
|---|---|
| 1 (direct) | 3,927 |
| 2 | 876 |
| 3 | 480 |
| 4 | 212 |
| 5 | 600 |
| 6-9 | 219 |
| 10-18 | 53 |

164 distinct terminals for the chained rows (721 for all superseded rows), maximum depth 18, 0 cycles, every chain ends in a live row.
Two integrity findings: **1 row whose survivor does not exist** (the survivor was deleted physically) and **1 cross-person link**
(a work-space row superseded by a personal row, written by the nightly consolidation on 2026-10-04). Both must be skipped by any
flattening and the second one is a candidate isolation issue (a person's history must never include another person's row).
`superseded_by` is read by nobody except the counts of `overview.py`: chains are untidy, not harmful.

### 2.5 Other numbers

- 0 memories with `confirmed_at`; 1 with a recorded `provenance` (the rest inferred). `conflicts`: 2 rows, since July.
- `valid_from` present on 10,158 of 10,217 non-journal rows, but equal to the creation date on 1,137 of them: on older
  rows it is an ingestion stamp, not the date of the fact (see `scripts/backfill-fact-keys.py`).
- Live distilled-from-document memories: about 3,100 of the 3,536 live non-journal rows of A and B; ~85% as the audit said.
- 0 `fact_key` groups with more than one live value (the invariant holds). 5,038 superseded rows carry a `fact_key`.

## 3. Remediation plan

Order: nothing below runs for real before the owner has read the dry-run numbers.

1. **Chain flattening, dry-run first.** `POST /v1/memories/flatten-chains?user_id=…&dry_run=true` (default) and
   `scripts/memory-chain-flatten.py` (dry-run by default, `--apply` needed). Per superseded row whose successor is itself superseded:
   find the terminal live row (cap 40 hops, per-person: stop at a user boundary), report. With apply: set
   `superseded_by` = terminal AND keep the previous pointer in `superseded_via` (written once, never overwritten), so the chain
   is still reconstructible (the history endpoint uses `superseded_via` when present). Skipped and reported, never re-pointed: missing
   survivor, cross-person link, cycle, non-live terminal. Nothing is deleted; a second apply finds nothing to do. Value: low
   (nothing reads it); do it only if the owner wants a clean graph or a faster history query.
2. **Report and alarm.** `scripts/memory-supersession-report.py` calls `GET /v1/memories/supersession-report` (counts only: by day,
   by person, with/without `fact_key`, same-text count, chain count). It exits 1 when any day (or the last `--days`) exceeds
   `SUPERSESSION_DAILY_ALARM` (default 400). It is read-only and counts ALL paths, which is what the §244 cap cannot do.
   Proposed cron: daily after the nightly consolidation, same `ntfy-run` wrapper.
3. **Bulk first ingest guard (proposal, not built).** The cheapest fix for the 25/10 shape is a per-person per-day counter in
   `_supersede_by_fact_key`: past N the winner is chosen as today but the trail entry is replaced by ONE summary line. It would
   have turned 1,439 journal entries into a handful. Changes write behaviour: owner decision.
4. **Journal rule (proposal).** Keep verbatim: mem0 `UPDATE`/`DELETE` trail entries (the only copy of rewritten text; 64 entries in total).
   Candidates for compaction: `fact_key` and `full-consolidation` entries, which are redundant with the loser rows themselves
   (text, `superseded_by`, `superseded_at` are on the row): after 90 days replace each daily batch by one entry with the count,
   the keys count and the ids range, or archive them with the `archived` tag. The trail is 94% of the journal: 4,901 entries are `fact_key` format, 20 are `full-consolidation`, 64 are mem0 `UPDATE`/`DELETE`.
   Journal rows are not searched as facts (filtered by tag), so the effect is on size, the journal timeline UI and the
   consolidation input. Apply nothing before the owner decides.
5. **Second person's backlog / consolidation cap.** The second person's first full consolidation had 183 candidate clusters (11-08) and 147
   (11-15) against a cap of 200 per run: it drains in about two runs; no change needed beyond watching the report.

## 4. Temporal model

Derived, never invented: no new truth is stored.

- `valid_from`: payload `valid_from`, else the creation date (`valid_from_source: payload | created_at`). Flag `valid_from_reliable=false`
  when it equals the creation date of a distilled row (ingestion stamp, §2.5).
- `valid_to`: the successor's `valid_from` when the successor's `valid_from` is later than the row's own and reliable; otherwise
  `superseded_at`. The field `valid_to_source` says which one. `superseded_at` is the day ERI LEARNED of the change, at day granularity.
- Per-fact history by `fact_key`: all rows of that person and key, sorted by `valid_from`, with state `live | superseded | archived`,
  provenance kind, confidence, who/what superseded (path: `fact_key-write`, `consolidation`, `outdated-by-person`, unknown; derived from
  the row's own fields, trail entries are not parsed), and `same_text_as_previous`.
- Per-chain history by memory id: walk forward along `superseded_via`/`superseded_by` to the live terminal and backwards through
  the rows whose pointer is this id; cap on depth and per-node person check.
- Questions it can answer: «what was X in March», «how did X change over the last 6 months», «what is the previous value»,
  «since when do we believe the current value». Questions it must NOT answer: «was it true on that day» (only «what did the brain
  record by then»), «why did it change», any fact without a `fact_key` or without a chain (no history exists for it).
- Must NOT: turn a model inference into a certain fact. Every entry carries its provenance kind; entries whose provenance is
  `conversation` or `derived` and unconfirmed are labelled as such; the endpoint never modifies state, never ranks, never writes.
- Out of scope: ranking by history, bi-temporal retrieval, a separate fact table.

## 5. Epistemic fields and active verification

Fields already in the payload: provenance kind (`stated` / `document` / …), `confidence` (distilled only), `confirmed_at` +
`confirmations` (never set today). Proposed: `last_verified_at` = `confirmed_at` or the date of a document that restated the same value
(derived, not stored).

**«Is this still true?» card** (proposal, built on «Da rivedere», phase 3): candidates are live `fact_key` facts of categories that
change (address, employer, phone, status), kind `stated|document|conversation`, with no verification in 12 months. Limits so it
is not annoying: at most 1 card per person per day, at most 3 per week, none in the first 7 days of an account, never during a
conversation, 30 days of silence after a «later», the same fact never asked twice within 90 days, an «ignore» counts as «later»,
a global switch per person. Actions reuse confirm / outdated; confirm sets `confirmed_at` (which the weight already rewards),
outdated retires the row (never deletes). No new ranking.

## 6. Metrics

From the benchmark (`mem0-api/tests/bench/`, SPEC §255): recall@k, MRR, precision@k, superseded-value rate, contradiction surfaced
rate, cross-person leak (must be 0), temporal-history answerable rate, `fact_key` supersession correctness. Operational (report
script): supersessions per day per path, chains count, trail share of the journal, confirmed share, memories without provenance.

## 7. Risks

- Flattening re-points a pointer that nothing reads: the risk is a future reader assuming `superseded_by` is the DIRECT successor.
  Mitigation: `superseded_via` keeps the original.
- History over unreliable `valid_from` can read as authority: the response states the source of each date and says «recorded», not «true».
- Cross-person rows (1 found): the endpoint must stop at the person boundary and the matrix tests assert it.
- A report alarm that fires on the first big ingest of a new person: expected, and the alarm text says so.
- Trail compaction deletes nothing but changes what the journal UI shows: owner decision, apply after a dry-run count.

## 8. Phases and effort

| Phase | Content | Days | State |
|---|---|---|---|
| 0 | This document + read-only measurements | 0.5 | done |
| 1 | Benchmark harness, baseline | 2 | done (SPEC §255) |
| 2 | History endpoint, report, flatten dry-run | 2 | done (SPEC §256) |
| 3 | Real flatten run after owner approval; alarm cron | 0.5 | owner |
| 4 | Journal compaction rule and bulk-ingest summary line | 1.5 | owner decision |
| 5 | «Is this still true?» card + limits + tests | 3 | owner decision |
| 6 | `memory_history` tool for the assistant, then re-run the benchmark and compare | 1.5 | follow-up |

## 9. Decisions for the owner

1. Flatten chains for real (with `superseded_via` kept), or leave them (nothing reads them)?
2. The journal rule (§3.4): compact after 90 days, archive, or leave.
3. A summary line instead of one trail entry per call past N supersessions per person per day (changes write behaviour).
4. The cross-person link and the missing survivor: fix by hand (1 row each) after looking at them.
5. The verification card and its limits (§5), and whether `confirmed_at` should lift facts older than a year back into review.
6. Alarm threshold (`SUPERSESSION_DAILY_ALARM`, default 400) and the cron slot.

## 10. Findings: `fact_key` supersession across documents (2026-11-16, counts only, SPEC §280)

Read-only aggregates over the whole history (person A = the one with most rows, B = the second; never mixed). Key classes are shown
only when they are in the ingest prompt vocabulary; any other key is invented by the model and can embed personal data (some do), so it is aggregated.

**Code facts.** The key is assigned by the distillation LLM (`DISTILL_WEEKLY_PROMPT` in `mem0-ingest/ingest.py`): «reuse the same key for the same fact even when the value differs», with the keys already in use injected, plus the umbrella-key regex. Nothing in `_supersede_by_fact_key` looks at source, document, period or entity: the query is `user_id` + `fact_key` + not superseded/archived. The docstring's «payslip» sentence explains why it collapses across documents; it is a rationale, not a guard. The same function is also called by `supersede-sweep`.

**Counts** (5,038 superseded rows carry a `fact_key`; survivor found through `superseded_by`):

| | A | B |
|---|---|---|
| retired by a survivor of the SAME document | 6 | 6 |
| retired by a survivor of a DIFFERENT document, different month | 2,283 | 1,356 |
| different document, same month of `valid_from` | 220 | 156 |
| survivor (or loser) without `source_doc_id`, mostly survivors of the 2026-09-13 run | 1,006 | 0 |

So «same document» practically never happens: cross-document is the design, and a pure lineage rule alone would switch supersession off. The load-bearing part is the list of classes that really hold one value at a time.

By day (all cross-document except the handful above): 2026-09-13 A 2,463 rows (1,704 cross-document, 755 survivor without a document id, 147 distinct keys), 2026-09-20 A 717, 2026-10-25 B 1,436 (1,431 cross-document, 122 keys). The 755 on 09-13 have survivors from an older distillation version that never stored `source_doc_id`.

**Concentration.** Largest retired groups by class: `home_address` A 441 (from 430 documents), `bank_iban` A 335, `employer` A 90, `date_of_birth` A 65, `phone_mobile` A 54 / B 53, `home_address` B 191, `landlord` B 54, `bank_iban` B 58, plus model-invented classes (account numbers, mandate references, dossier numbers, pets, study programme: 100-ish each). Classes with several legitimate simultaneous values (accounts, mandates, dossiers, vehicles, pets) are the ones the rule should not collapse; identity and contact classes are the ones it was made for.

**Digit signature (hash of the digits in the text, compared inside SQL, no text read).** Of the cross-document retirements, 819 (A) and 553 (B) differ in digits from the survivor in a different month, 66 and 117 have the same digits, 1,398 and 686 have none. The signature is coarse (a year or date inside the sentence changes it) so «different digits» is an upper bound on «different value», and «no digits» (names, institutions) cannot be judged without reading text: **not determined, and not read**.

**Verdict.** Too aggressive for classes with unbounded cardinality, correct for single-valued identity/contact classes. Where exactly: the missing class distinction in `_supersede_by_fact_key` (no document or entity check) combined with a prompt that asks for singular keys and mandatory reuse. Restatements are a minority of the 5,038 (228 same text, 169 same digits).

**Fix.** SPEC §280: `FACT_KEY_SUPERSEDE_MODE=lineage` (default `legacy`, current behaviour), global-class list, `fact_key_related` links, and `POST /v1/memories/fact-key-restore` (dry-run, soft, compare-and-set).

**Dry-run on production with the default global list (counts).** Computed by an SQL emulation of the planner (same buckets; not the endpoint itself), years and dates stripped before the digit comparison, rows already marked outdated-by-person excluded. A: 1,450 `restore_candidate`, 915 undecidable (no digits), 866 global class (kept retired), 107 same digits, 99 same text, 73 retired by another path (survivor with a different or no `fact_key`: consolidation, review), 5 same document. B: 440 candidates, 445 undecidable, 427 global, 118 same text, 66 same digits, 17 other path, 5 same document. Candidates by day: A 2026-09-13 1,019, 2026-09-20 360, 2026-07-27 26; B 2026-10-25 428. 717 of the 1,891 candidates have a survivor that is itself superseded. Candidates include `bank_iban` (84, A), the two salary keys (76, A) and model-invented classes (A 1,031, B 336).

**Calibration.** These are UPPER bounds. A digit signature still differs for any reformulation that adds or drops a number, and a check on the digit signature of `date_of_birth` (truly single-valued) showed it «interleaving» before dates were stripped. A candidate means «another document, different numbers», not «a different real-world value». Whether the 1,360 no-digit rows are separate entities or restatements, and whether `home_address` rows are the person's own address or another party's, **cannot be determined without reading text and was not read**.

**Risks of the fix (owner decisions).** (1) Corrections written without a document id (conversation memory, onboarding, MCP `add_memory`) never retire a non-global class in `lineage` mode: a corrected rent or IBAN leaves the old value live next to the new one. (2) Without the salary keys in `FACT_KEY_GLOBAL_CLASSES`, payslips accumulate as N live rows again. (3) `history.py` `by_value` shows overlapping live values. (4) The restore tool refuses to apply unless the server runs in `lineage` mode, otherwise the next write or sweep would retire the restored rows again.

## 11. From a list of global classes to a policy per class (SPEC §287)

§280 answered «when may a value retire another one?» with a flat list of «global» classes plus a same-document rule. The list was the weak part: it had to be extended by hand, it could not say that a payslip is *one per month* or that an account is *one per IBAN*, and it left the three known gaps of §10 (document-less corrections never retire anything, salary keys needing an owner decision, `by_value` overlapping). The question is not «is this class global» but «what does a newer value of this fact mean». Four answers cover everything seen in the data:

| Policy | A newer value of... | Key shape | Examples |
|---|---|---|---|
| `single` | the same fact replaces the old one, whatever the document or even no document | `class` | home address, employer, date of birth, general reference salary |
| `per_period` | the SAME period replaces; other periods coexist | `class:YYYY-MM` | payslips, periodic expense totals |
| `per_entity` | the SAME entity replaces; other entities coexist; a new entity is added | `class:<entity>` (identifiers hashed) | bank accounts, vehicles, mandates, meters |
| `explicit_only` | never retires: only an explicit statement does | `class:<name>` | pets, allergies |

Everything else is `unknown`: it never retires, not even inside one document (three accounts under one invented key was the original disaster), and it is linked with `fact_key_related` and counted (`GET /v1/memories/fact-key-policies`) so the registry can grow.

**One registry, three readers.** `packages/brain_core/facts/classes.py` is the only declaration. The server resolves a stored key to `(class, policy, bucket)` with `policy.py`; the distillation prompt of `mem0-ingest` is generated from the same file (rules paragraph and per-area vocabulary); the report labels use the registry names. A test checks both directions (every class is in the prompt, every key shape in the prompt resolves). The prompt and the server therefore cannot disagree about what `bank_account:...` means. brain-assist cannot import it (its image copies one file of `brain_core`), so a test checks its canonical keys against the registry instead.

**Legacy keys are resolved at read time, not re-keyed.** `bank_iban` becomes `bank_account` with the entity taken from the single valid IBAN in the row text; if there is none, or more than one, the row has no bucket and is never retired. `salary_net_monthly` and its siblings are `single` for a row without a document (what the person said they earn) and `per_period` for a row from a document (the month of `valid_from`), so a payslip distilled under the old key is never replaced by a raise stated in conversation and the other way round. Area prefixes (`contact_home_address`) are ignored as before.

**Identifiers never live in a key.** For classes whose entity is a secret identifier the discriminator is a salted hash (`FACT_KEY_SALT`, default constant) and only when the identifier is *visible in the fact text* (an IBAN with a valid check, a plate or id of at least six characters). A last-4 is never an identity: two accounts could share it and one would silently disappear. If the identifier disagrees with the text, or is absent, the key loses its discriminator and the row is unresolved. Canonicalization runs in ingest before any log line and again in `add_memory` before the journal trail, because MCP and conversation writes skip ingest.

**Document-less writes.** A `single` class may now be superseded by a write with no document (the gap of §10). For `per_period` and `per_entity` the same bucket is needed. The consensus rule for fact-dated classes (a date of birth: the majority of documents wins) used to be reachable only for documents; opening document-less writes would let three documents retire a correction typed by the person, so a value the person stated (provenance `stated`) or confirmed (§166) beats the consensus inside its bucket. A conversation row with no confirmation stays a minority, as before.

**Explicit closure is not sticky.** `POST /v1/memories/fact-key-retire` soft-archives a bucket, but the write path ignores archived rows: an old statement ingested late that still names the closed account creates a new live row. A tombstone (a closed-entity marker read by the planner) is the follow-up; it was left out because it changes the meaning of «archived» for the whole store.

**Known residual risk (named, not engineered away).** A `single` fact written without a document carries `valid_from` = today by default: «my address was X until last year», said today, outranks a newer document-derived address. The same risk exists in legacy mode. It would need the person to say a date the extractor does not capture; it is not solved here.

**Restore.** The dry-run now classifies each superseded row by the same rules and a simulation of the live rows around it: `keep_policy_<policy>` (the rules would have retired it too), `skip_would_displace_live` (it would win and retire a live value: a person looks), plus the old buckets; counts per policy and per class, never text. Apply restores `restore_candidate` only, and since a candidate is by construction not retired by the rules, a write or sweep right after cannot retire it again (a test runs both after an apply).
