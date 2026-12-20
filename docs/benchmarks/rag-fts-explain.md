# The full-text leg of `/v1/search`: where its time goes (EXPLAIN, 2026-12-19)

Diagnosis only (D0 (f) of the data-plane plan): nothing was created or changed. The statement is
the FTS leg of `eri-rag-api` `search()` copied byte for byte, with the parameters inlined the way
psycopg2 sends them (`= ANY(ARRAY['<user>'])`, text literals). It ran on the live database inside
`BEGIN READ ONLY` with `statement_timeout = 30s` and `lock_timeout = 1s`, then `ROLLBACK`.
The scope name is redacted as `<user>`.

**Database:** PostgreSQL 16.14, `eri_rag` ~530 000 chunks, 18 GB with its indexes; GIN indexes
`eri_rag_fts` (simple, 380 MB) and `eri_rag_fts_it` (italian, 373 MB); one scope holds ~363 000 of
the rows. Settings: `work_mem` 16 MB, `random_page_cost` 1.1, `effective_cache_size` 3 GB, jit off.

## Numbers

Each term twice: the first run reads from disk what is not cached ("cold"), the second finds it
in shared buffers ("warm"). `matched` = rows the two GIN indexes return for the scope (all three
parallel processes together).

| Term | matched | Execution cold | Execution warm | of which: GIN index scans (warm) | disk read (cold) |
|---|---:|---:|---:|---:|---:|
| `contratto di affitto` | 11 | 22.7 ms | 3.8 ms | 2.0 ms | 19.4 ms |
| `passaporto` | 48 | 22.5 ms | 6.5 ms | 1.0 ms | 18.6 ms |
| `fattura` | 312 | 61.6 ms | 18.5 ms | 1.6 ms | 45.4 ms |
| `2024` | 3 033 | ~120 ms | 115.7 ms | 2.0 ms | 7.1 ms |
| `euro` | 6 687 | ~290 ms | 256.7 ms | 1.8 ms (+ 11.8 ms user index) | 28.2 ms |

Planning: 1.3-6.4 ms.

## Reading

1. **The indexes are used, and they are not the cost.** Every plan is
   `BitmapOr(eri_rag_fts, eri_rag_fts_it)` → `Bitmap Heap Scan`, with the `user_id` filter
   applied on the heap rows (for `euro` the planner also ANDs `eri_rag_user_idx`, 12 ms to build
   a bitmap of 363 000 rows). Warm, the two GIN scans together take 1-2 ms on every term.
2. **The time is `ts_rank` re-parsing the text of every matched row.** The `ORDER BY score`
   computes `to_tsvector('simple', …)` and `to_tsvector('italian', …)` again for each matched row
   (the index holds the lexemes, not the vector `ts_rank` needs). Warm, that is ~110 µs of CPU per
   matched row over the three processes: 18 ms for 312 rows, 116 ms for 3 000, 257 ms for 6 700.
   The cost grows with how COMMON the term is, not with the table size; that is the p95 of 74 ms
   and the max of 135 ms measured on 20 real queries (rust-plan-data-plane §2.1).
3. **Cold, it is disk reads of GIN and heap pages**: 18-45 ms on rare terms, dominant there.
4. **The planner's estimates are 10x off** (2 653 rows estimated per index on every term, the GIN
   default), so even an 11-row result is planned with 2 parallel workers. Harmless here (Gather
   Merge adds ~2 ms), noted for completeness.

## What it would justify (not done, a decision for later)

- A **stored `tsvector`** per configuration (a nullable column filled in batches, then a GIN index
  built `CONCURRENTLY`, in a window decided by the owner) would let `ts_rank` read the vector
  instead of re-parsing the text: on common terms most of the warm time above (tens to hundreds
  of ms). It costs ~2 x the text size on disk and a re-index of the two GIN indexes on the new
  columns; the master plan keeps it out of Phase 0.
- Cheaper alternatives to measure first: rank only the first N matches by a cheap order
  (`ts_rank_cd` on a bounded subset), or one configuration instead of two in the rank.
- Rust would not change any of this: the work is inside Postgres.

## How to repeat it

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '30s';
SET LOCAL lock_timeout = '1s';
EXPLAIN (ANALYZE, BUFFERS, SETTINGS)
SELECT id, payload,
       GREATEST(ts_rank(to_tsvector('simple', payload->>'text'), websearch_to_tsquery('simple', :'q')),
                ts_rank(to_tsvector('italian', payload->>'text'), websearch_to_tsquery('italian', :'q'))) AS score
  FROM eri_rag
 WHERE payload->>'user_id' = ANY(ARRAY[:'u'])
   AND (to_tsvector('simple', payload->>'text') @@ websearch_to_tsquery('simple', :'q')
     OR to_tsvector('italian', payload->>'text') @@ websearch_to_tsquery('italian', :'q'))
 ORDER BY score DESC LIMIT 8;
ROLLBACK;
```

(`psql -v u=<scope> -v q=<term>`; redact the scope before sharing a plan.)

## A plan, warm (`fattura`)

```
Limit (actual time=16.723..18.412 rows=8 loops=1)
  Buffers: shared hit=1050
  -> Gather Merge (rows=8) Workers Planned: 2, Launched: 2
     -> Sort (actual time=14.164..14.165 rows=6 loops=3)   top-N heapsort
        Sort Key: GREATEST(ts_rank(to_tsvector('simple', payload->>'text'), 'fattura'),
                           ts_rank(to_tsvector('italian', payload->>'text'), 'fattur')) DESC
        -> Parallel Bitmap Heap Scan on eri_rag (actual time=0.937..14.100 rows=104 loops=3)
           Filter: (payload->>'user_id') = ANY ('{<user>}'::text[])   Rows Removed by Filter: 44
           Heap Blocks: exact=107
           -> BitmapOr (actual time=1.577..1.578)
              -> Bitmap Index Scan on eri_rag_fts    (actual time=1.012 rows=276)
              -> Bitmap Index Scan on eri_rag_fts_it (actual time=0.564 rows=450)
Planning Time: 1.957 ms
Execution Time: 18.472 ms
```
