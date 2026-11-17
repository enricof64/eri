-- rollback/0016_google_sync_state.sql — undo migrations/0016_google_sync_state.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0016_google_sync_state.sql
--
-- What is lost: reconcile timestamps, failure counters and applied names; the worker rebuilds them.

ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS nc_applied;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS fail_count;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS last_reconcile;
DELETE FROM schema_migrations WHERE version = '0016_google_sync_state';
