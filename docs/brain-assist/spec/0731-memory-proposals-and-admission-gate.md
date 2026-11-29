## 731. Memory proposals and the admission gate (2026-11-29, branch `feat/mem-doc-extraction`)

**Why.** After the classifier (§730) the extractor still wrote whatever it returned: preferences, relationships and health facts went
straight into memories, its `evidence` was never checked against the text and confidence (self-declared) decided admission. Block B2
of `docs/design/2026-11-29-memories-from-documents.md`: per-fact subject, speech act and verbatim evidence; a code gate that
admits, proposes or drops; a SEPARATE table for what waits for a person.

### 731.1 Contract

- **Extraction v6** (`distill.render_extract_prompt`, `DISTILL_EXTRACT=v6`, default; `v5` keeps the old prompt and gate). Every fact carries `subject`
  (`owner` | `household` | `third:<Name>` | `unclear`), `speech_act` (`asserted` | `option` | `quoted` | `hypothetical` | `negated`) and `evidence`, a quote COPIED from the document.
  A document about a family member or another person is extracted for the person it concerns (`third:<Name>`), never as facts about the owner. Prompt variants
  `strict` / `recall` (`DISTILL_EXTRACT_VARIANT`, default `recall`): the second says that an official document addressed to the owner normally yields facts.
- **Gate** (`ingest_core/admit.py`, no model), in order: secret in `fact` or `evidence` -> drop; evidence not found in the text (NFKC, case-fold, joined hyphenation,
  `...` segments, >= 90% ordered tokens for OCR noise) -> drop; a number of 2+ digits of the fact not in the text -> drop; not `asserted` -> drop; subject: owner/household
  pass, `third` becomes a proposal only for a third-party or household-member document, otherwise drop; a third-party sheet cannot state a fact about the owner; a `propose`
  document turns every survivor into a proposal; a category in preference / health / identity / relationship is a proposal; a preference also needs a first-person quote;
  the rest is admitted. Confidence is stored, never a gate. Drop reasons are counted and logged (never the text).
- **Classifier c2**: `subject=family_member` (partner, child, parent) -> `propose`; a declarative `third_party` sheet in a contacts/CRM folder -> `propose`; a `mixed` subject
  no longer applies to a personal note that merely mentions relatives; a Paperless document that names the owner is `likely`, not `certain`.
- **Table `memory_proposals`** (migration `0021`, rollback): fact, category, subject (`owner`/`household`/`third`), subject_ref, speech_act, evidence, fact_key, valid_from,
  confidence, reason (`sensitive_category` | `propose_document` | `third_party_fact` | `household_member`), source/doc/title/hash, classification, status
  (`pending`/`confirmed`/`rejected`/`expired`), `expires_at` (+60 days), decided_at/by, memory_id. Unique per (user, document version, fact): a rerun never duplicates and a rejected
  fact is not proposed again for the same version. Nothing that reads memories reads it.
- **API** (`mem0api/proposals.py`, registered before `memories`): `POST /v1/memory-proposals` (the distiller's batch, idempotent), `GET /v1/memory-proposals?status=&doc_id=`,
  `GET /v1/memory-proposals/count`, `POST /{id}/confirm`, `POST /{id}/reject`, `POST /confirm-doc` (one document at a time). Listing and counting first mark overdue pending ones
  `expired`. Confirm creates the memory through the normal write path with `confirmed_at` set (a human act) and `provenance = {kind: document, via: proposal, quote}`; a proposal
  about a contact (`third`) confirms into that contact's CRM note when exactly one contact matches the name, otherwise 409 and nothing is written. A decided proposal answers 409.
- **Deploy order (important).** `DISTILL_CLASSIFY=on` (§730) makes `propose` documents complete with no fact WITHOUT this block; with v6 they produce proposals, which need
  migrations 0020 and 0021 applied and mem0-api running this image. If the ingest is deployed before that, start with `DISTILL_CLASSIFY=shadow`.
- Not changed on purpose: no reader of memories, no existing memory (the ~2,700 live distilled ones are untouched), no RAG indexing, no dashboard (B3).

### 731.2 Tests and what is verified

- `test_admit.py` (14): evidence normalisation / segments / OCR slack / inventions, number check, every drop reason, secret in evidence alone, sensitive categories,
  first-person preference, propose documents, third-party and household subjects, confidence not a gate, duplicates.
- `test_distill_v6.py` (3, fake HTTP and model): a skipped document writes nothing and completes with its verdict; verified facts become memories (with `evidence_verified`)
  while the invented one and the non-assertion never appear and the sensitive one is a proposal; a doubtful document makes only proposals.
- `mem0-api/tests/test_memory_proposals.py` (9): idempotent insert and scope check, hash normalisation, expiry-on-read without any DELETE, route order, confirm creates a
  confirmed document memory, decided proposals answer 409, reject never deletes, other people's proposals are untouched, a contact proposal never becomes a memory.
  Migration test (additive table, exact rollback, plan) and `migrations_gate` ok.
- Real model (`local-nothink`, T=0, 3 repeats, 53 documents, pipelines `current` and `extract2`): wrong facts on negatives 24 -> 0, sensitive facts admitted 24 -> 0, expected proposals admitted 9 -> 0, musts matched 15/51 -> 45/60, precision 0.70 -> 1.00 (design doc section 11.4; results `eval/results/*-b2-*.summary.json`).
- NOT verified: a run over the real corpus (the volume of proposals per week and the confirm-into-CRM path against a live Monica), the `strict` variant on a weaker model.
