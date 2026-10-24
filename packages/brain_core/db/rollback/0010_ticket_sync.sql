-- rollback/0010_ticket_sync.sql — undo migrations/0010_ticket_sync.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0010_ticket_sync.sql
--
-- What is lost: the mapping between tickets and remote issues (the tickets stay,
-- no longer synced), the sync cursors, the outbound queue, the identities.
-- Run it BEFORE rollback/0008 and rollback/0007 if those must go too.

DROP TABLE IF EXISTS brain_sync_identities;
DROP TABLE IF EXISTS brain_sync_deliveries;
DROP TABLE IF EXISTS brain_sync_outbox;
DROP TABLE IF EXISTS brain_sync_state;
DROP TABLE IF EXISTS brain_comment_remote;
DROP TABLE IF EXISTS brain_ticket_remote;

DELETE FROM schema_migrations WHERE version = '0010_ticket_sync';
