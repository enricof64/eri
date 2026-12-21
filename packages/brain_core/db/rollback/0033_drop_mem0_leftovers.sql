-- rollback/0033_drop_mem0_leftovers.sql — undo migrations/0033_drop_mem0_leftovers.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0033_drop_mem0_leftovers.sql
--
-- Recreates the two tables EMPTY (the 10 shadow-log rows of December are not restored; they were counts only).

CREATE TABLE IF NOT EXISTS memory_shadow_log (
    id      bigserial   PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now(),
    user_id text        NOT NULL,
    metrics jsonb       NOT NULL,
    texts   jsonb
);
CREATE INDEX IF NOT EXISTS memory_shadow_log_at_idx ON memory_shadow_log (at);
CREATE INDEX IF NOT EXISTS memory_shadow_log_user_idx ON memory_shadow_log (user_id);

CREATE TABLE IF NOT EXISTS mem0migrations (
    id      uuid PRIMARY KEY,
    vector  vector(1024),
    payload jsonb
);

DELETE FROM schema_migrations WHERE version = '0033_drop_mem0_leftovers';
