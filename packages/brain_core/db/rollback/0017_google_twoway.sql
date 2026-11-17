-- rollback/0017_google_twoway.sql — undo migrations/0017_google_twoway.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0017_google_twoway.sql
--
-- What is lost: the identity map, the conflict log, the pair state. Every pair is a plain one-way
-- mirror again (which rebuilds its own state from Google). Nothing already written to Google or
-- Nextcloud is touched.

DROP TABLE IF EXISTS brain_google_conflicts;
DROP TABLE IF EXISTS brain_google_links;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS cal_tz;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS last_stats;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS last_plan;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS approve_once;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS review_state;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS dry_run;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS write_enabled;
ALTER TABLE brain_google_calendars DROP COLUMN IF EXISTS sync_mode;
ALTER TABLE brain_google_features DROP COLUMN IF EXISTS scopes;
DELETE FROM schema_migrations WHERE version = '0017_google_twoway';
