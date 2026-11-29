## 729. Memories from documents: evaluation corpus, harness and baseline (2026-11-29, branch `feat/mem-doc-eval`)

**Why.** The distiller turns every document of a person's folders into memories ABOUT that person, with the folder owner as the
subject by construction. Quiz options, mock-up screens and other people's sheets became "facts" (audit of 2026-11-28), and nothing
measured the distiller, so no change to its prompt could be judged. This section adds the measurement; it changes no behaviour.
The whole design of the series (classifier, per-fact extraction, `memory_proposals`, `nodistill`, decay, summaries) is
`docs/design/2026-11-29-memories-from-documents.md`.

### 729.1 Contract

- `mem0-ingest/eval/corpus.py`: 49 INVENTED documents (it/en/fr) with the true `doc_type`, `subject`, `decision`, the `must` facts of the
  positive controls (`extract` or `propose` mode), `allow` and `forbid` patterns. Nothing real: a test fails on a non-example e-mail
  domain or an IBAN-shaped string.
- `mem0-ingest/eval/scoring.py`: pure scoring. A fact admitted on a negative document is wrong (or one matching `forbid`); a
  `propose`-mode fact found among the ADMITTED facts is a policy violation; admitted facts of category preference/health/identity/relationship
  are counted; recall on the `must` list; precision; classifier accuracy when a pipeline reports a classification.
- `mem0-ingest/eval/run_eval.py`: runs a pipeline against the corpus with a REAL model, one request at a time (`LLM_BASE_URL`,
  `LLM_MODEL` default `local-nothink`, `LLM_API_KEY` from the environment, never printed), `--temperature`, `--repeat`, `--only`, `--out`.
  Pipelines: `current` (production prompt and acceptance gate), `relaxed` (recall experiment).
- `ingest_core.distill.render_weekly_prompt(...)`: the weekly prompt exactly as `run_weekly_distill` renders it (the loop now calls it), so
  the harness measures the real prompt. No behaviour change.
- Baseline committed: `mem0-ingest/eval/results/baseline-b0-current-t0x3.json` (147 runs). Numbers in the design doc, section 11.1.

### 729.2 Tests and what is verified

- `mem0-ingest/test_eval_harness.py` (no network, no model): corpus integrity (unique ids, known types, regexes compile, every audit class
  covered, languages it/en/fr, synthetic), scoring rules (wrong fact, tolerated proposal, secret in a proposal, `propose` vs `extract` must,
  an oracle gets perfect scores).
- Run against the real model on 2026-11-29 (`local-nothink`, same backend and parameters as the `eri-nothink` alias of the ingest): the
  baseline above. Quiz, survey, interview, guide, persona, template, translation, quotation, conditional, negation and secret documents
  already produce nothing with today's prompt; application captures leak (9 of 18 runs); recall on positives is 0.29.
- NOT verified: a weaker or older model (the incidents predate the current prompt/model and cannot be reproduced on it), a real-length
  scan corpus, the 2,100 real distilled memories (that is the B1 dry-run).
