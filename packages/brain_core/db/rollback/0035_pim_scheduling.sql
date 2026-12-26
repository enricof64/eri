-- rollback/0035_pim_scheduling.sql — undo migrations/0035_pim_scheduling.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0035_pim_scheduling.sql
--
-- What is lost: the ledger of invitations, confirmed addresses, proposals and the scheduling inbox. Events and cards are untouched.
-- Stop the eri-pim service first.

DROP TABLE IF EXISTS pim.sched_inbox;
DROP TABLE IF EXISTS pim.sched_proposal;
DROP TABLE IF EXISTS pim.sched_address;
DROP TABLE IF EXISTS pim.sched_ledger;
ALTER TABLE pim.cal_object DROP COLUMN IF EXISTS sched_mode;
DELETE FROM brain_settings WHERE key = 'pim.scheduling';
DELETE FROM schema_migrations WHERE version = '0035_pim_scheduling';
