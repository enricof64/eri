-- rollback/0034_pim_import.sql: undo migrations/0034_pim_import.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0034_pim_import.sql
--
-- What is lost: the import journal (provenance, undo log, review list, cut-over switch). The imported contacts and events
-- themselves stay: they are ordinary rows of the tables 0033 made. Stop `eri-pim` first.

DROP VIEW IF EXISTS pim.import_no_scheduling;
DROP TABLE IF EXISTS pim.import_review;
DROP TABLE IF EXISTS pim.import_undo;
DROP TABLE IF EXISTS pim.import_record;
DROP TABLE IF EXISTS pim.import_area;
DROP TABLE IF EXISTS pim.import_run;

DELETE FROM schema_migrations WHERE version = '0034_pim_import';
