-- rollback/0015_google_connect.sql — undo migrations/0015_google_connect.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0015_google_connect.sql
--
-- What is lost: every linked Google account (refresh tokens), the calendar choices and the
-- sync state. Revoke the grants first (Disconnect in the dashboard) or people keep an
-- orphan grant in their Google account. Mirrored calendars already in Nextcloud stay.

DROP TABLE IF EXISTS brain_google_pushed;
DROP TABLE IF EXISTS brain_google_events;
DROP TABLE IF EXISTS brain_google_calendars;
DROP TABLE IF EXISTS brain_google_oauth_states;
DROP TABLE IF EXISTS brain_google_features;
DROP TABLE IF EXISTS brain_google_accounts;
DELETE FROM schema_migrations WHERE version = '0015_google_connect';
