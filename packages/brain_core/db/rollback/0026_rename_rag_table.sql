-- rollback/0026_rename_rag_table.sql — undo migrations/0026_rename_rag_table.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0026_rename_rag_table.sql
--
-- Renames the table and its indexes/constraints/sequences back to the old prefix.
-- Nothing is lost. Stop mem0-ingest and eri-rag-api first, then start the OLD images.
-- Refuses to run if both tables exist.

DO $$
DECLARE r record;
BEGIN
    IF to_regclass('public.jarvis_rag') IS NOT NULL AND to_regclass('public.eri_rag') IS NOT NULL THEN
        RAISE EXCEPTION 'both jarvis_rag and eri_rag exist: nothing was changed';
    END IF;

    IF to_regclass('public.eri_rag') IS NOT NULL THEN
        ALTER TABLE public.eri_rag RENAME TO jarvis_rag;
    END IF;

    IF to_regclass('public.jarvis_rag') IS NOT NULL THEN
        FOR r IN
            SELECT c.relname FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'i'
               AND c.relname LIKE 'eri\_rag\_%'
        LOOP
            EXECUTE format('ALTER INDEX public.%I RENAME TO %I', r.relname, 'jarvis_rag_' || substr(r.relname, length('eri_rag_') + 1));
        END LOOP;

        FOR r IN
            SELECT conname FROM pg_constraint
             WHERE conrelid = to_regclass('public.jarvis_rag') AND conname LIKE 'eri\_rag\_%'
        LOOP
            EXECUTE format('ALTER TABLE public.jarvis_rag RENAME CONSTRAINT %I TO %I', r.conname, 'jarvis_rag_' || substr(r.conname, length('eri_rag_') + 1));
        END LOOP;

        FOR r IN
            SELECT c.relname FROM pg_class c
             WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'S'
               AND c.relname LIKE 'eri\_rag\_%'
        LOOP
            EXECUTE format('ALTER SEQUENCE public.%I RENAME TO %I', r.relname, 'jarvis_rag_' || substr(r.relname, length('eri_rag_') + 1));
        END LOOP;
    END IF;
END $$;

DELETE FROM schema_migrations WHERE version = '0026_rename_rag_table';
