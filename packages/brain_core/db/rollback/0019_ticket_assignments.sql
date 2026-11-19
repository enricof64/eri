-- rollback/0019_ticket_assignments.sql — undo migrations/0019_ticket_assignments.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0019_ticket_assignments.sql
--
-- What is lost: the hand-off records (who handed what to whom, their results). The tickets, their
-- comments and the events of the trail (kind handoff.*) stay: they are rows of older tables.

DROP TABLE IF EXISTS brain_ticket_assignments;
DELETE FROM schema_migrations WHERE version = '0019_ticket_assignments';
