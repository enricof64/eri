-- rollback/0048_agent_ledger_claims.sql: undo migrations/0048_agent_ledger_claims.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0048_agent_ledger_claims.sql
--
-- What is lost: the live claims (they expire within an hour anyway). Switch AGENT_LEDGER_CLAIMS_ENABLED off first.

DROP TABLE IF EXISTS agent_ledger_claim;
DELETE FROM schema_migrations WHERE version = '0048_agent_ledger_claims';
