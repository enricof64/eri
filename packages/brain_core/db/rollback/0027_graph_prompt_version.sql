-- rollback/0027_graph_prompt_version.sql — undo migrations/0027_graph_prompt_version.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0027_graph_prompt_version.sql
--
-- What is lost: only the stamp of the prompt version of each cache row (the rows and the graph are untouched).
-- mem0-api re-adds the column at run time (`_ensure_graph_cache`), so run this with mem0-api stopped.

ALTER TABLE IF EXISTS mem_graph_cache DROP COLUMN IF EXISTS prompt_version;
ALTER TABLE IF EXISTS doc_graph_cache DROP COLUMN IF EXISTS prompt_version;

DELETE FROM schema_migrations WHERE version = '0027_graph_prompt_version';
