-- rollback/0038_pim_sync.sql — undo migrations/0038_pim_sync.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0038_pim_sync.sql
--
-- What is lost: the links, the sync state, the audit of runs and the confirmations, and the origin of past changes. Events, contacts and
-- the change log itself are untouched. Stop the eri-pim service and the sync runner first.

DROP TABLE IF EXISTS pim.sync_confirm;
DROP TABLE IF EXISTS pim.sync_run;
DROP TABLE IF EXISTS pim.sync_state;
DROP TABLE IF EXISTS pim.sync_link;
ALTER TABLE pim.change_log DROP COLUMN IF EXISTS uid;
ALTER TABLE pim.change_log DROP COLUMN IF EXISTS origin;
DELETE FROM brain_settings WHERE key = 'pim.sync';
DELETE FROM schema_migrations WHERE version = '0038_pim_sync';
