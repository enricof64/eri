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
  documenti diversi, hanno ritirato i valori precedenti. Stesso percorso del 13/09 (2.465) e del 20/09 (922). Il tetto del PR #363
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
