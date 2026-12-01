## 807. Memory networks, reflect and entity pages: Hindsight ideas, minimal additive changes (2026-12-01, branch `docs/track-wiki-specs`)

Design and plan; **nothing is implemented**. The owner asked to integrate the ideas of Hindsight
(<https://github.com/vectorize-io/hindsight>, paper <https://aclanthology.org/2026.acl-demo.27.pdf>) **into our memory system**, not to run it
beside ours. Code facts were read on `origin/main` (32a21ae8f) on 2026-12-01.

### 807.1 What Hindsight is, and what could be verified

- **Licence: MIT** (the `LICENSE` file of the repository, «MIT License, Copyright (c) 2025 Vectorize AI, Inc.», read on 2026-12-01).
  MIT is compatible with our AGPL-3.0-only; we would still adopt **ideas only** and keep a notice if anything were ever copied.
  The README says the optional `hs-*` models (a 114M-parameter reranker, a small embedder) are MIT too; not checked file by file.
- Paper (arXiv abstract, <https://arxiv.org/abs/2512.12818>, the same work as the ACL demo): memory organised into **four logical
  networks: world facts, agent experiences, synthesised entity summaries, evolving beliefs**; three operations **retain, recall,
  reflect**; a temporal, entity-aware layer plus a reflection layer that «reasons over that bank to produce answers and update beliefs
  traceably». Reported: 39% → 83.6% over a full-context baseline with a 20B open model on LongMemEval/LoCoMo, and 91.4% /
  89.61% with a larger backbone. These are the authors' numbers; the README says two university/press groups reproduced them. We did not rerun them.
- README (repository): four retrieval strategies run **in parallel** (semantic, keyword/BM25, graph over entity/temporal/causal links,
  temporal range), fused with **reciprocal rank fusion**, then a cross-encoder rerank and a token budget. Storage: PostgreSQL + pgvector.
  Background consolidation produces «observations» with evidence and a proof count; «mental models» are standing answers rewritten in
  the background. Memory banks are isolated.
- **Not verified:** the ACL demo PDF is compressed and could not be text-extracted here, so the names of its internal components were
  not read; this section takes only what the abstract and the README say. Re-read the PDF before quoting mechanism names in user-facing text.

### 807.2 Comparison: what we already have

| Hindsight idea | What ERI has today (code) | Gap |
|---|---|---|
| **World facts** | mem0 memories with `user_id`, `category`, `tags`, `project`; **`fact_key` supersession** (newest `valid_from` wins, §memories `_supersede_by_fact_key`, `facts.py` sweep); `valid_from`; provenance (§166 `provenance.py`); proposals from documents wait for a «yes» (`proposals.py`, migration 0021) | none to speak of; stronger than Hindsight on correctness (supersession, provenance, human confirmation) |
| **Experiences** | Journal entries (`journal.py`), coding sessions (`/v1/sessions/`), chat history | not tagged as «experience» in memory reads; no time-range question (`occurred_at` window) in `/v1/ask` |
| **Entity summaries** | graph entities with mentions and neighbours (`graph.py`, Kuzu, `/v1/graph/entity/{name}`); «Cosa so di te su X» computed **on demand** (`memory_review.py`) | the summary is **not persisted** and not browsable; recomputed per question |
| **Evolving beliefs / opinions** | nightly **insights** with `evidence_ids` and «no evidence, no insight» (`insights.py`) | no confidence, no update-on-new-evidence, no distinction between a confirmed fact and an inference in recall |
| **Retain** (LLM extracts facts, entities, time) | end-of-conversation distillation, `add_memory`, document-derived proposals, entity extraction cached in `mem_graph_cache` | fine |
| **Recall: semantic + keyword + graph + temporal, RRF, rerank** | `/v1/ask` fans one query across layers; documents use pgvector + full text + RRF + `sb-reranker` | the memory layer is semantic only; no temporal filter; no graph hop in recall |
| **Reflect** (reason over memories to answer and update) | `ask_brain`, review queue, nightly insights | beliefs are not updated by reflection |

### 807.3 Minimal additive proposals (no migration of existing rows, no new service)

Everything below is **additive metadata and one background job**; nothing changes the `fact_key` rules, the provenance rules, or
who may write what.

**M1. Network label as a derived field.** `network ∈ {world, experience, entity, belief}` is **computed on read** in the memory
and `/v1/ask` responses (a memory with `fact_key`/category `personal|finance|…` = world; journal and sessions = experience; entity
pages (M3) = entity; beliefs (M4) = belief). No stored column; a client may filter by it. Cost: one function and one response field.

**M2. Temporal and entity-aware recall in `/v1/ask`.** Add two optional parameters: `as_of` / `between` (uses `valid_from`, journal date
and session date, all already stored) and `entity` (restricts or boosts by graph neighbours through the existing
`_graph_related`). Fuse the new candidate lists with the existing **RRF** rather than adding a ranker. Default behaviour unchanged.

**M3. Entity pages, as wiki pages.** The persisted entity summary is exactly a wiki page (§806): a page of `type: entity` under a
`reference`-free wiki «Entities», with front matter `entity: <graph node>`, `evidence: [memory ids]`, `generated: true`, `generated_at`.
A nightly job regenerates only the pages whose evidence changed (hash of evidence ids), with a hard limit per night, and a human edit
turns `generated` to `false` and stops regeneration for that page. Person entities follow the existing CRM/privacy rules: a page about
another person never contains what only the owner may know, and is created only on request. This gives Hindsight's «entity summaries»
**and** a browsable place, without a new store.

**M4. Beliefs with confidence and evidence.** A belief is a memory with `metadata.kind = "belief"`, `confidence` (0-1),
`evidence_ids`, `updated_by = "reflect"`; it **never supersedes a fact** and never enters `fact_key` supersession. Rules:
(1) recall labels it «belief, N evidence» and prompts say it is an inference; (2) a reflect run raises or lowers `confidence` when new
evidence arrives and **deletes the belief when its evidence is gone** (same rule as insights today); (3) the person can confirm
(turns it into a world fact through the existing proposal path with `confirmed_at`) or reject (a tombstone so it is not regenerated);
(4) beliefs about third parties are **not generated**. This is the smallest piece that realises «evolving opinions» without letting
an inference be trusted as a fact, the exact failure the provenance work (§166) was built to stop.

**M5. Reflect as a job, not a service.** Extend the nightly insights job: input = new memories, journal and sessions since the last
run; output = new/updated beliefs (M4) and entity-page refreshes (M3). Budgeted (items per night, LLM calls per night, runs only when
the GPU is idle, like the other nightly jobs). `ask_brain` gains an optional `reflect: true` that spends more reasoning on one question
and **never writes**.

**M6. Evaluation before enabling.** Reuse the memory/answer eval harness (§729, §162): add a small synthetic LongMemEval-style set
(temporal questions, knowledge updates, abstention) and compare recall with and without M2; M4/M5 stay behind a flag until the
beliefs are measured to help and not to hurt (false-belief rate counted).

**What we do not do:** no second memory store, no Hindsight service in the stack (it would duplicate memories in a separate
Postgres and cost an LLM call per retained item), no change of the isolation model (one memory bank per scope already exists), no
automatic opinions about people. Because Hindsight is MIT and speaks pgvector, a **connector** (read-only import of a Hindsight bank
into proposals) can be added later through the providers layer if someone asks.

### 807.4 Phases (each one PR)

| Phase | PR | Surface |
|---|---|---|
| H1 | `network` derived label + `as_of`/`between` and `entity` on `/v1/ask`, RRF fusion, tests | mem0-api |
| H2 | Synthetic temporal/update/abstention eval set and a baseline run in CI-free mode (no server load) | tests |
| H3 | Entity pages nightly job (depends on wiki W1/W2, §806) | mem0-api + wiki |
| H4 | Beliefs: schema in metadata, recall labelling, confirm/reject in the review queue | mem0-api + dashboard |
| H5 | Reflect job extension + `reflect: true`, flag off by default | mem0-api |

**First implementation PR: H1** (small, read-only, no migration).

### 807.5 Tests and what is verified

Verified: licence file, README, abstract, our code paths named above. Not verified: ACL PDF internals, Hindsight's numbers (not rerun),
and our own recall quality (no measurement yet; H2 produces it).
