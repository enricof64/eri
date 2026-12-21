# eri-rag-api freeze (data plane D3-D4)

**Status: accepted by the owner on 2026-12-24.** The decision to move the RAG reads and writes to Rust is taken (data-plane
steps D3 and D4 of the Rust plan; see [rust.md](rust.md)). This page says what "frozen" means for the Python
`eri-rag-api/`, who may still touch it, when the freeze starts and when it ends. Nothing here changes code.

## Why a freeze

D3 ports the RAG reads (search, documents, document, sources, stats, about) with the SQL copied one to one, and runs
the Python and the Rust answers side by side on real traffic for seven days. D4 ports the writes (chunker, queue,
distillation, erase and export) and then turns the Python service off. Both steps compare the two implementations
against the same golden vectors. A Python change in the middle moves the target: the vectors are regenerated, the
shadow has to start again, and a bug that exists in only one of the two cannot be told from a port error.

## What it means

From the day the freeze starts until the day D4 ends (Python service off, or the rollback decision):

- **No change to `eri-rag-api/` in Python**: no new route, no changed SQL, no changed chunking, no changed ranking,
  no new environment switch, no dependency bump that changes behaviour.
- **Exceptions, and only these:** a security fix, or a bug that loses or corrupts data or exposes another person's
  data. Such a fix goes into **both** implementations in the same pull request cycle, with a new golden case that
  fails before and passes after. It is labelled `rag-freeze-exception` and says in its first line why it cannot wait.
- Allowed without an exception: documentation, comments, and tests that do not change what the service answers.
- **Not frozen:** `packages/brain_core/auth` and `packages/brain_core/scopes` (the vectors are regenerated with every
  change, D1 holds the Rust side to them), `eri-brain-api/`, `eri-brain-ingest/` (it has its own freezes, per source,
  during its own dry runs), the Rust crates, and everything else.

## Does ERI Files need Python changes to `eri-rag-api` in the next two or three weeks? No

Checked on 2026-12-21 in the code and in the plans, and re-read on 2026-12-24 (ERI Files is in production now, schema v9; the conclusion holds):

- The server of ERI Files (`rust/bins/eri-files-server`, `rust/crates/eri-files-core/src/pipeline.rs`) talks to the RAG
  only through its **stage 6**, `RagApiIndexer`: `POST /v1/ingest` and `DELETE /v1/source/{doc_id}`. Both exist today and
  the body it sends is accepted as is (`source` is free text, `tags`, `category`, `content_hash` and `pipeline_version`
  are fields of `IngestRequest`). The tag and category route it needs for classification, `PATCH /v1/documents/tags`,
  was merged on 2026-12-20 (#121).
- Stage 6 is **off** (`ERI_FILES_STAGE6`) and stays off until the cutover from Nextcloud and Paperless (F3), which the
  Rust plan puts **after** P5b. The cutover is weeks away and is not a Python change either: it is a switch of who
  writes the index.
- The folder-sharing plan (`eri-files-folder-sharing.md`, PRs #159 and #140) lives entirely in the SQLite index of the
  Files server: schema, effective role, filters on `changes`, `search` (by name), `trash`, `ops`. It names no RAG route.
  PR #159 and PR #140 (both merged) touch no file under `eri-rag-api/`.
- Two things in the Files plan **would** need a RAG change, both later than D4, so they are born in Rust:
  1. the **index rename** (moving a document updates its `doc_id` instead of delete and re-embed), F3 or later;
  2. **semantic search per space or folder with metadata filters** (`GET /{space}/search` delegating to the RAG), not
     before the server has more than name search.

  A third one is a design question for the day stage 6 is on: documents of a **shared folder** are indexed under the
  owner's scope today, so a folder member would not see them in a semantic search. That needs a per-folder scope
  decision in the RAG, after D4.

If one of these moves earlier than D4, it is a Rust-first change in the new service, not an exception to this freeze.

## When it starts

The freeze starts when the D3 branch opens, which is when D2 (the transparent proxy and the actor in shadow) is merged
and deployed in shadow. The plan develops D3 while D2's fourteen days of shadow run. It does **not** start on a
calendar date; it starts when these are true:

| Before day 1 | State on 2026-12-24 |
|---|---|
| #155 (`fix/authz-coherence`) merged: it edits `eri-rag-api/server.py` and its tests | done: #155 was closed as superseded, its eight fixes are in main via #169 |
| #160 (`local-embed` / `local-rerank` default names) merged: it edits `eri-rag-api/server.py` | done |
| #150, #156, #157 (golden matrix, `eri-authz`, `eri-pg`) merged, with their follow-ups #167 and #169 | done |
| D2 merged and running in shadow | not started (only the `eri-actorsig` contract, #197, is in) |
| The tag and category route (#121) merged | done |
| Branch `rag-fts-relaxed` (relaxed full-text search, three experiments, all off) decided: port it **before** day 1 or park it with the freeze | parked: the benchmark shows no variant wins and p95 is over the threshold, so the recommendation is to park it |

A branch with an `eri-rag-api/` diff that is not merged on day 1 is either merged before or becomes work for the Rust
side after D4.

**Start (accepted, provisional): Monday 2027-01-11**, provisional. It assumes that D2 (20 to 30 hours of agent work) is ready for its shadow by then. If D2 is
late the freeze is late with it; it is never started early "to be safe", because a freeze with no work behind it only
blocks fixes.

## When it ends, and the hard cap

It ends with D4: the Python `eri-rag-api` is turned off, or the rollback decision is taken
(`ERI_RAG_IMPL=python` for one release). The plan says two to three weeks; that is the
**development** time. The calendar is longer because both steps carry a shadow that needs the Python side unchanged:

| Stage | Time |
|---|---|
| D3 development (overlaps the D2 shadow) | 1.5 to 2 weeks |
| D3 shadow, at least 2,000 searches, no undeclared difference | 7 days |
| D4 development (writes, queue, chunker, erase and export) | 2 weeks |
| D4: ingest unchanged and green | 7 days |

That is **about six to eight weeks** from day 1, not two to three. **Hard cap: eight weeks** from the start date
(2027-03-08 for a start on 2027-01-11), with a checkpoint at week four. At the cap the owner decides between
extending, or lifting the freeze and keeping Python as the one implementation (the D3 reads stay in shadow only).
Lifting the freeze is never silent: it is a line in this page.

## Procedure for an exception

1. Say in the pull request why the fix cannot wait for D4.
2. Fix Python and the Rust branch together, and add the golden case to the shared vectors.
3. If the Rust side is in shadow, restart the count of days only when the fix changes an answer the shadow compares.
4. Add a line to the log below.

## Log

| Date | What | Who decided |
|---|---|---|
| 2026-12-21 | Page written as a proposal; no freeze in force | - |
| 2026-12-24 | Accepted by the owner; start conditions updated (#155 superseded by #169, #160, #159, #140 merged); provisional start 2027-01-11 unchanged; freeze still not in force until day 1 | owner |
