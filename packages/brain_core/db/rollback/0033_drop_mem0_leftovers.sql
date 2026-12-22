-- rollback/0033_drop_mem0_leftovers.sql — undo migrations/0033_drop_mem0_leftovers.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0033_drop_mem0_leftovers.sql
--
-- Recreates mem0migrations EMPTY, exactly as 0001_baseline defines it (columns, primary key, both indexes), so the schema
-- after this down equals the one before 0033 (what scripts/migrations_roundtrip.py checks).
-- memory_shadow_log is NOT recreated: no migration in this repository ever created it (it came from the old 0028, applied in
-- production from a branch that was never merged; its 10 rows were counts only), so a fresh install has no such table and
-- recreating it here would make the schema differ from the one before 0033.

CREATE TABLE IF NOT EXISTS mem0migrations (
    id      uuid NOT NULL,
    vector  vector(1024),
    payload jsonb,
    CONSTRAINT mem0migrations_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS mem0migrations_hnsw_idx
    ON mem0migrations USING hnsw (vector vector_cosine_ops);
CREATE INDEX IF NOT EXISTS mem0migrations_text_lemmatized_idx
    ON mem0migrations USING gin (to_tsvector('simple', payload->>'text_lemmatized'));

DELETE FROM schema_migrations WHERE version = '0033_drop_mem0_leftovers';
