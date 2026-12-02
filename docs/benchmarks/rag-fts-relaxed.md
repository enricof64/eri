# eri-rag-api retrieval: relaxed FTS fallback and a wider rerank pool

Measured 2026-12-02 with `scripts/eval/rag_modes.py` (`run --server ... --set K=V`, then `compare`) on the
same 266 queries (133 exact-term, 133 paraphrase; 133 sampled chunks of the real Brain corpus), retrieval
only, read-only against the live DB. Doc-level metrics, top 10, GPU reranker. Aggregates only.

## What was tried

* **A, relaxed FTS** (`RAG_FTS_RELAXED=1`): when the strict `websearch_to_tsquery` (AND) leg returns fewer
  than `RAG_FTS_MIN_ROWS` (5) rows, append rows from an OR-style `to_tsquery` over the significant terms
  (stopwords and tokens under 3 chars dropped, `simple` + `italian`, ranked by `ts_rank_cd`, AND rows first).
  `RAG_FTS_RELAXED_MODE=or` is a plain OR of all terms; `pairs` (default) is OR of the AND of every pair of
  the 6 longest terms.
* **B, wider pool** (`RAG_CAND_LIMIT`, `RERANK_TOPN`): per-leg limit and rerank depth, output still `limit`.

## Results (rerank mode, doc level, vs. current production behaviour)

| variant | MRR all | MRR exact | MRR paraphrase | R@10 paraphrase | p50/p95 ms (all) |
|---|---|---|---|---|---|
| base (prod) | .492 | .724 | .260 | .44 | 108/155 |
| A, plain OR | .487 | .734 | .241 | .39 | 982/5473 |
| A, pairs | .491 | .750 | .232 | .39 | 234/683 |
| B, 40 / topn 30 | .499 | .730 | .267 | .45 | 212/332 |
| B, 100 / topn 50 | .497 | - | - | - | 251/390 |
| A pairs + B | .512 | .764 | .260 | .44 | 303/610 |

Only B has latency under 400 ms p95 and none of its gains is significant (paired bootstrap CI includes 0
for rerank MRR; hybrid-mode chunk-level MRR is +.012, CI excludes 0, but it vanishes after rerank).
A raises FTS-only paraphrase MRR from .003 to .016-.034 and fixes the zero-row problem (145 of 266 queries
had no FTS row, 0 with A), but the added OR rows enter RRF with the same weight as vector hits, so
hybrid-mode paraphrase MRR **drops** (.248 -> .208/.212, CI excludes 0), the rerank cannot recover it, and
the OR query costs 0.1-0.8 s p50 (p95 up to 5 s) on 494k chunks. A+B helps exact-term queries (rerank MRR
+.040, CI excludes 0) but paraphrase is flat and p95 is 610 ms.

## Conclusion

* The paraphrase ceiling is not the candidate pool: widening the pool to 100/50 changes nothing, so the
  target chunk is simply not in the vector top 100 and is not lexically reachable either.
* No variant meets the acceptance bar (clear paraphrase gain, exact-term no regression, p95 < 400 ms), so
  **both flags ship OFF / at today's values** (`RAG_FTS_RELAXED` unset = 0, `RAG_CAND_LIMIT` unset = 0,
  `RERANK_TOPN` default 12). The code path with the flags unset is the previous behaviour (refactored into
  `fts_candidates` / `rrf_merge` / `rerank_merged`, same SQL, same fusion).
* Rollback: leave or unset the env vars; there is nothing to undo.
* Next ideas, not done: weight relaxed rows below vector rows in RRF, query expansion / HyDE on the
  paraphrase side, a better vector recall (embedding of a short summary per chunk), exact-term gains from
  `pairs` behind a lexical-looking-query heuristic.
