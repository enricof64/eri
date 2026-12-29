-- rollback/0047_agent_ledger.sql: undo migrations/0047_agent_ledger.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0047_agent_ledger.sql
--
-- What is lost: every ledger entry, proof and usage row. Nothing else reads these tables; switch
-- AGENT_LEDGER_ENABLED off first or the routes answer 503 `ledger.unavailable`.

DROP TABLE IF EXISTS agent_ledger_use;
DROP TABLE IF EXISTS agent_ledger_evidence;
DROP TABLE IF EXISTS agent_ledger_entry;
DROP TABLE IF EXISTS agent_ledger_subject;
DELETE FROM schema_migrations WHERE version = '0047_agent_ledger';
