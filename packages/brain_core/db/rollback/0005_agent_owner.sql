-- rollback/0005_agent_owner.sql — undo migrations/0005_agent_owner.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0005_agent_owner.sql
--
-- What is lost: which person owns which agent scope (brain_users.owner_id).
-- Back to the pre-0005 rules: an owner is just a `reader` of their agents'
-- memories until the column is filled again (scripts/migrate-agent-owner.py,
-- or the «Accessi alle memorie» page). No grant is touched. Rolling the IMAGES
-- back never needs this file: old images ignore the column.

DROP INDEX IF EXISTS brain_users_owner_idx;
ALTER TABLE brain_users DROP CONSTRAINT IF EXISTS brain_users_owner_id_fkey;
ALTER TABLE brain_users DROP COLUMN IF EXISTS owner_id;

DELETE FROM schema_migrations WHERE version = '0005_agent_owner';
