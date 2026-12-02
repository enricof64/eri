-- 0026_rename_rag_table.sql
--
-- The document RAG table gets the project's own name: the table and every index,
-- constraint and sequence whose name starts with the old prefix are renamed to
-- `eri_rag` / `eri_rag_*`. Nothing else changes: same columns, same rows, same
-- index definitions (a rename is metadata only, it does not rebuild anything).
--
-- Deploy order (docs/operate/upgrade.md, docs/operate/rename-rag-table.md): stop the
-- writers (mem0-ingest, eri-rag-api), take a backup, run this, start the new images.
-- The new eri-rag-api refuses to start while the old table exists (it would
-- otherwise create an empty `eri_rag` next to the full one).
--
-- * ACCESS EXCLUSIVE lock for a few milliseconds, on one table.
-- * IDEMPOTENT. A second run finds nothing to rename.
-- * SAFE on a database where both tables exist (a new install where eri-rag-api
--   started before the baseline ran): the EMPTY one is dropped, the other is kept;
--   if both hold rows the migration stops and touches nothing.
-- * REVERSIBLE. ../rollback/0026_rename_rag_table.sql renames everything back.
--   A dump taken before this migration restores into the old name: restore it,
--   then run the down (docs/deploy/backup-restore.md).

DO $$
DECLARE
    old_oid   regclass := to_regclass('public.jarvis_rag');
    new_oid   regclass := to_regclass('public.eri_rag');
    old_rows  bigint;
    new_rows  bigint;
    r         record;
BEGIN
    IF old_oid IS NOT NULL AND new_oid IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM public.jarvis_rag' INTO old_rows;
        EXECUTE 'SELECT count(*) FROM public.eri_rag' INTO new_rows;
        IF new_rows = 0 THEN
            DROP TABLE public.eri_rag;
        ELSIF old_rows = 0 THEN
            DROP TABLE public.jarvis_rag;
        ELSE
            RAISE EXCEPTION 'both jarvis_rag (% rows) and eri_rag (% rows) hold rows: merge by hand, nothing was changed',
                old_rows, new_rows;
        END IF;
    END IF;

    IF to_regclass('public.jarvis_rag') IS NOT NULL THEN
        ALTER TABLE public.jarvis_rag RENAME TO eri_rag;
    END IF;

    -- indexes (a primary key / unique constraint is renamed together with its index)
    FOR r IN
        SELECT c.relname FROM pg_class c
         WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'i'
           AND c.relname LIKE 'jarvis\_rag\_%'
    LOOP
        EXECUTE format('ALTER INDEX public.%I RENAME TO %I', r.relname, 'eri_rag_' || substr(r.relname, length('jarvis_rag_') + 1));
    END LOOP;

    -- constraints that have no index of their own (CHECK, FOREIGN KEY)
    FOR r IN
        SELECT conname FROM pg_constraint
         WHERE conrelid = to_regclass('public.eri_rag') AND conname LIKE 'jarvis\_rag\_%'
    LOOP
        EXECUTE format('ALTER TABLE public.eri_rag RENAME CONSTRAINT %I TO %I', r.conname, 'eri_rag_' || substr(r.conname, length('jarvis_rag_') + 1));
    END LOOP;

    -- sequences (none today: the id is a uuid; here for a database that had a serial one)
    FOR r IN
        SELECT c.relname FROM pg_class c
         WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'S'
           AND c.relname LIKE 'jarvis\_rag\_%'
    LOOP
        EXECUTE format('ALTER SEQUENCE public.%I RENAME TO %I', r.relname, 'eri_rag_' || substr(r.relname, length('jarvis_rag_') + 1));
    END LOOP;
END $$;
