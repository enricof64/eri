-- rollback/0037_token_idle.sql — undo migrations/0037_token_idle.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0037_token_idle.sql
--
-- What is lost: the idle timeout of the tokens that had one (they then live until their expires_at) and the first-use stamp
-- (a token would announce its first use again if the migration is re-applied: it is backfilled from last_used_at then).

ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS first_used_at;
ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS idle_days;

DELETE FROM schema_migrations WHERE version = '0037_token_idle';
