-- rollback/0031_rag_lifespan_indexes.sql — undo migrations/0031_rag_lifespan_indexes.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0031_rag_lifespan_indexes.sql
--
-- What is lost: nothing but speed. The three indexes serve /v1/documents/query and the folder
-- prefix search. On a database where eri-rag-api ran before 0031 they were ITS indexes: its next
-- start rebuilds them with a plain CREATE INDEX, which blocks writes to eri_rag for the whole
-- build. On a large table, prefer leaving them in place and deleting only the schema_migrations
-- row (the last statement), or rebuild them with CREATE INDEX CONCURRENTLY before starting it.

DROP INDEX IF EXISTS eri_rag_doc_date_idx;
DROP INDEX IF EXISTS eri_rag_doc_head_idx;
DROP INDEX IF EXISTS eri_rag_doc_prefix_idx;

DELETE FROM schema_migrations WHERE version = '0031_rag_lifespan_indexes';
