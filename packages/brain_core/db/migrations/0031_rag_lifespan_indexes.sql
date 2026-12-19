-- 0031_rag_lifespan_indexes.sql
--
-- The three eri_rag indexes that until now only eri-rag-api's startup created (its lifespan):
--
--   eri_rag_doc_prefix_idx  doc_id with text_pattern_ops: `LIKE 'prefix%'` on a folder (SPEC §21.6)
--   eri_rag_doc_head_idx    one row per DOCUMENT (chunk 0): POST /v1/documents/query list/count
--   eri_rag_doc_date_idx    the same heads by document date (SPEC §119)
--
-- With them here the migration runner owns the whole eri_rag schema, so a service that never runs
-- DDL at startup (a future reader of the same table) finds the same indexes.
--
-- Safe on a large live database (eri_rag can be ~500k rows / 18 GB):
-- * NAMES AND DEFINITIONS ARE THE LIFESPAN'S, byte for byte. Where eri-rag-api already ran, the
--   three indexes exist under these names and every statement below is SKIPPED BEFORE ANY LOCK:
--   the guard reads the catalog (to_regclass) first, because a plain `CREATE INDEX IF NOT EXISTS`
--   takes the table's SHARE lock before it notices the name, and would queue behind an ingest
--   transaction that holds eri_rag for minutes (and every writer would then queue behind it).
-- * A MISSING index is built here only on a small table. Above ~50 000 rows the build would block
--   writes for the length of a scan of the whole table, so it is NOT done: a WARNING says which
--   index is missing and the runner goes on. Build it by hand, without blocking writers:
--       CREATE INDEX CONCURRENTLY IF NOT EXISTS <name> ON eri_rag ...;   (the statement below)
--   (docs/operate/rag-indexes.md). eri-rag-api's startup still creates a missing one as before.
-- * lock_timeout 5 s: a small table locked by a long writer makes this skip with a WARNING,
--   it never stalls the start of the stack.
-- * IDEMPOTENT. A second run finds all three and does nothing.
-- * REVERSIBLE. ../rollback/0031_rag_lifespan_indexes.sql drops the three indexes (read its note).

DO $$
DECLARE
    big_table CONSTANT bigint := 50000;
    est       bigint;
    r         record;
BEGIN
    IF to_regclass('public.eri_rag') IS NULL THEN
        RETURN;      -- no RAG table yet: eri-rag-api's startup creates table and indexes together
    END IF;
    -- the planner's estimate, or the pages at ~2 rows each when it was never analysed (-1). Catalog
    -- columns only: pg_relation_size() would take a lock on eri_rag, which is what this file avoids.
    SELECT GREATEST(c.reltuples::bigint, c.relpages::bigint * 2) INTO est
      FROM pg_class c WHERE c.oid = 'public.eri_rag'::regclass;
    FOR r IN
        SELECT * FROM (VALUES
            ('eri_rag_doc_prefix_idx',
             $i$CREATE INDEX IF NOT EXISTS eri_rag_doc_prefix_idx
        ON eri_rag ((payload->>'doc_id') text_pattern_ops)$i$),
            ('eri_rag_doc_head_idx',
             $i$CREATE INDEX IF NOT EXISTS eri_rag_doc_head_idx
        ON eri_rag ((payload->>'user_id'), (payload->>'source'), created_at)
        WHERE (payload->>'chunk_index') = '0'$i$),
            ('eri_rag_doc_date_idx',
             $i$CREATE INDEX IF NOT EXISTS eri_rag_doc_date_idx
        ON eri_rag ((payload->>'user_id'), (payload->>'doc_date'))
        WHERE (payload->>'chunk_index') = '0'$i$)
        ) AS t(name, ddl)
    LOOP
        CONTINUE WHEN to_regclass('public.' || r.name) IS NOT NULL;
        IF est > big_table THEN
            RAISE WARNING 'index % is missing on eri_rag (~% rows): not built here, it would block writes for the whole build. Create it with CREATE INDEX CONCURRENTLY (docs/operate/rag-indexes.md)', r.name, est;
            CONTINUE;
        END IF;
        BEGIN
            SET LOCAL lock_timeout = '5s';
            EXECUTE r.ddl;
        EXCEPTION WHEN lock_not_available THEN
            RAISE WARNING 'index % not built: eri_rag is locked by another transaction (eri-rag-api creates it at its next start)', r.name;
        END;
    END LOOP;
END $$;
