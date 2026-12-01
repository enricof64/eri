-- rollback/0024_capture_events.sql — undo migrations/0024_capture_events.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0024_capture_events.sql
--
-- What is lost: the raw capture events and the capture session bookkeeping. Summaries and lessons already
-- stored are rows of mem0_memories and stay. Revoke the capture tokens first or the hooks keep getting 503.

DROP TABLE IF EXISTS capture_events;
DROP TABLE IF EXISTS capture_sessions;
DELETE FROM schema_migrations WHERE version = '0024_capture_events';
