## 163. Document answers: documents reach the model, read inside one document, memories never outrank documents (2026-11-06, branch `feat/rag-quality`)

**Why.** On the eval of §162 every failure was a number from a personal document. The traces showed why: (1) `ask_brain` waited `ASK_BUDGET_S` = 2.5 s for `/v1/ask`, which takes 3.3–6.4 s with documents (embedding + CPU rerank), so it answered from the memories-only fast lane in 22 of 25 calls of one run and 44 of 44 of another — the model almost never saw a document passage and trusted distilled memories instead; (2) nothing could read *inside* a document the model had already found: its only options were 400-character snippets ranked over the whole Brain, or `estrai_da_documenti` (an extraction model over the whole document, 90–130 s per call), so a table row or a clause took 10–22 steps; (3) OCR'd amount columns lose the decimal separator («292307» for 2.923,07); (4) the end-of-conversation memory turned the assistant's own (wrong) numbers into "facts"; (5) «a casa» + «c'è» prefetched the home state for a mortgage question.

### 163.1 What changed (brain-assist only; no re-embedding, no service change)

- **`ask_brain` waits for the documents.** New `ASK_TOOL_BUDGET_S` (default 7 s) for the tool's wait on the full `/v1/ask`, capped at `TOOL_TIMEOUT_S − 1` so the fast-lane fallback still answers, never below `ASK_BUDGET_S` (which stays the prefetch/knowledge budget). Document hits now carry `doc_id` and `chunk`.
- **`leggi_documento`** (`assist/tools/doc_read.py`, read-only, last in `CANONICAL`): `doc_id` + `query` | `page` | `chunk`. It loads the document's chunks (`GET /v1/document`, first readable personal scope), finds the matching ones — the query verbatim (spacing and case aside), then the RAG's own hybrid search restricted to that document (`POST /v1/search` with `doc_id_prefixes`), then word overlap (numbers and codes included) — at most 4 matches, each **with the chunk before and after it**, merged into ranges and joined without eri-rag-api's 100-character overlap, at most 8000 characters. The head says how many chunks the document has, so the model can read on with `chunk=`. A citation number when the client shows sources. When the text has three or more bare 4–7-digit numbers that are not years, a one-line note says OCR'd amounts may have lost their decimal separator. `estrai_da_documenti`'s description now points to it for one document.
- **Memories are labelled as such.** The prefetch block says memories «may be incomplete or outdated; a document wins on numbers, dates and clauses»; `ask_brain` results with memories end with one line saying the same; `leggi_documento`'s hint says a document's number, date or clause comes from the document.
- **Extraction and OCR cents.** `EXTRACT_SYSTEM` says the last two digits of a separator-less OCR amount are the cents, and to use the decimals that make the document's totals add up.
- **End-of-conversation memory** (`memory_end`): the prompt says facts come from what the person says or confirms, not from numbers, dates or clauses the assistant read or computed; and a fact carrying a number (≥ 3 digits, separators ignored) that appears in an assistant answer and in none of the person's messages (nor in what was saved on request) is **not written** (`STATS.facts_unverified`, logged). Facts without numbers are unaffected.
- **Prefetch precision.** `home_state` is prefetched only when a home device or sensor word is present (lights, sockets, thermostat, temperature, sensors…): the bare word «casa» still routes to the home group but no longer prefetches.

### 163.2 Measured (owner's set, qwen38-27b `eri-nothink`, thinking high, verification off, side container with the production image)

Document subset = the 12 personal-document cases (+ two home cases as a prefetch check). Runs at night with the corrected memories; `base2`/`v3` ran at the same time (two llama-server slots), so their latencies are inflated alike.

| run | documents pass | wall time (12 cases) | median case | prompt tokens | `ask_brain` answered with documents / memories only |
|---|---|---|---|---|---|
| baseline (full run) | 8/12 | 34.6 min | 127 s | 1.39 M | 3 / 22 |
| baseline repeat (`base2`) | 6/12 | 79.2 min | 279 s | 2.07 M | 0 / 44 |
| this change, v1 | 9/12 | 19.3 min | 76 s | 2.48 M (one case 1.29 M) | 14 / 0 |
| this change, v2 (+ OCR note) | 7/12 | 18.0 min | 48 s | 1.49 M | 8 / 2 |
| this change, v3 (concurrent with `base2`) | 8/12 | 53.8 min | 239 s | 1.84 M | 12 / 1 |

Pass rate **7.0 → 8.0 / 12** on average (two baseline runs vs three) — within the run-to-run noise of single turns, so it is not claimed as proven; the failures that remain are mostly strict keyword checks on correct answers («non ti torna l'intero importo» for «parzialmente») and two expectations that predate a later change of contract in the documents. What is solid: documents now reach the model (3 fallbacks in 37 calls instead of 66 in 69); `estrai_da_documenti` is replaced by `leggi_documento` on single-document questions (0 vs 6–7 calls); **wall time about halved** in comparable conditions (34.6 → 18–19 min alone, 79 → 54 min concurrent); the false `home_state` prefetch is gone. Extraction alone (the 10 payslips of the set, 4 numeric fields, 31 checked values): **0/31 → 27/31** correct with the OCR-cents rule (the 4 left are gross vs base salary, not OCR). Known cost: a long reading loop can still pile up prompt tokens (1.05–1.29 M in one case of two runs; the baseline had 513 k).

Final full set: see the PR. Not done: neighbour expansion inside `/v1/ask` (the 4000-character `ask_brain` result could not hold it; `leggi_documento` does it on demand), re-embedding, reasoning changes, memory deletions.

**Tests.** `tests/test_doc_read.py` (verbatim and searched matches with neighbours, overlap written once, page/chunk navigation, other scope, unknown document, budget, OCR note, read-only in eval), `test_memory_end.py` (numbers only the assistant wrote, kept/dropped facts end to end), `test_router.py` (bare «casa»), `test_tools.py` (tool budget), CANONICAL tail tests, regenerated personal-prompt goldens.

