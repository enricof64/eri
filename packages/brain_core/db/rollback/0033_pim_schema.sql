-- rollback/0033_pim_schema.sql — undo migrations/0033_pim_schema.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0033_pim_schema.sql
--
-- What is lost: every row of the schema `pim` (cards, calendar objects, notes, interactions, reminders, change log).
-- Before the PIM goes live that is nothing; AFTER the cut-over take the export first (docs/dev/eri-pim.md, "Rollback").
-- Stop the eri-pim service before running it: the service holds connections to this schema.

DROP SCHEMA IF EXISTS pim CASCADE;

DELETE FROM brain_settings WHERE key = 'pim.enabled';

DELETE FROM schema_migrations WHERE version = '0033_pim_schema';
