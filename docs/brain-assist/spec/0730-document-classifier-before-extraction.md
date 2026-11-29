## 730. Document classifier before the extraction (2026-11-29, branch `feat/mem-doc-classifier`)

**Why.** The distiller extracted from every document of a folder as if it were about the folder's owner. The baseline of §729
shows the classes that still leak with today's prompt (application captures: invented balances, demo contacts, demo
intolerances) and a low recall on real records. Design: `docs/design/2026-11-29-memories-from-documents.md`, section 4.
Block B1 of the series; the extraction prompt is NOT touched here (B2).

### 730.1 Contract

- `ingest_core/classify.py`: `signals()` (free statistics: path, extension, source, question/option density, placeholders, distinct names,
  owner mention, first person, UI vocabulary, secret lines), `heuristics()` (certain / likely / unknown), `decide()` (verdict -> `extract` |
  `propose` | `skip`) and `classify_document()` (heuristics first; ONE short model call only for the ambiguous; garbage fields fall back to `unknown`
  -> `propose`; no JSON raises, so the candidate is retried like a failed extraction). A phone photo alone is never a UI capture: only a screens/mock-up
  folder or UI structure decides.
- Decision table: `personal_record` / `personal_note` about the owner, declarative -> `extract`; `unknown`, `mixed` or confidence < 0.7 -> `propose`;
  everything else (`third_party`, `interview_survey`, `reference`, `template_example`, `ui_capture`, `credentials`) -> `skip`. Skipped documents stay in the RAG.
- `ingest_core/secrets.py`: secret classes (private key, password + value, recovery code, PIN/CVV + digits, 5x5 key, token prefixes, Luhn card) returned as
  names, never values. Used here to spot a credentials document; B2 applies it to facts and evidence.
- `distill.run_weekly_distill`: after reading the document, `DISTILL_CLASSIFY` = `on` (default: only `extract` documents reach the extractor; `propose`
  documents complete with no fact until the proposals table of B2), `shadow` (classify and store, extract as before), `off`. `DISTILL_CLASSIFY_MODEL`,
  `DISTILL_OWNER_ALIASES`. The verdict goes to `POST /v1/distill/candidates/{id}/complete` (`classification`).
- Migration `0020_distill_classification` (+ rollback): `distill_candidates.doc_type, doc_subject, doc_author, doc_mode, decision, classification jsonb,
  classified_at`. Additive, nullable, nothing backfilled; the runtime DDL of eri-rag-api adds the same columns. `GET /v1/distill/candidates/stats` also returns `decisions`.
- `scripts/memory-doc-classify-dryrun.py`: read-only (`BEGIN READ ONLY` through `docker exec psql`), classifies the documents behind a user's live distilled
  memories, writes a PRIVATE aggregate report outside the repo (counts by type/decision, document hashes, memory counts). Refuses to write inside the repository.
- Harness pipeline `classified` in `mem0-ingest/eval/run_eval.py`.

### 730.2 Tests and what is verified

- `mem0-ingest/test_classify.py` (18 tests, no network, no model): secret classes and clean text, "a certain heuristic is never wrong on the corpus", no positive is called a
  certain negative, the phone-photo and screens-folder rules, unmarked quiz options, the decision table, no model call when certain, one call with head and statistics
  otherwise, garbage verdicts, retry on no JSON, wiring of path and owner aliases. `packages/brain_core/db/test_distill_classification_migration.py` (additive,
  exact rollback, dry-run plan); `scripts/migrations_gate.py` ok; eri-rag-api suite green.
- Real model (`local-nothink`, `eval/run_eval.py --pipeline classified`, 147 runs): wrong facts on negatives 24 -> 0 (application captures no longer leak), no positive lost, decision accuracy 0.98; the extraction prompt is unchanged, so recall is the baseline's (differences are model noise). Details: design doc, section 11.3. Result file `eval/results/classified-b1-t0x3.json`.
- Dry run on the real corpus (read-only): 1,764 documents classified; 614 documents (962 of ~2,700 live distilled memories) would be `skip`, 1,139 `extract`, 11 `propose`; about 170 are documents about household members. A first pass had to be redone because a stretch of model answers was malformed: the classifier now retries once and counts invalid verdicts.
- NOT done on purpose: nothing deployed, no migration applied, the ~2,100 existing memories untouched (the dry run only reports). Proposals, the extraction gate and
  `nodistill` come in B2 and B3.
