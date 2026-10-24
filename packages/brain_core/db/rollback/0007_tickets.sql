-- rollback/0007_tickets.sql — undo migrations/0007_tickets.sql. NOT run by migrate.py.
--
-- Run it by hand, in one transaction, and ONLY if 0007 must really leave the
-- schema (rolling back the code never needs it: older images ignore these
-- tables):
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0007_tickets.sql
--
-- What is lost: every ticket, comment, link, event, label and custom workflow.
-- Take a dump of the mem0 database first:
--   docker exec <postgres container> pg_dump -U mem0 mem0 | gzip > mem0-pre-rollback.sql.gz
--
-- Order: run this BEFORE rollback/0006_spaces.sql if both must go (the ticket
-- tables reference brain_projects). Children before parents.

DROP TABLE IF EXISTS brain_ticket_events;
DROP TABLE IF EXISTS brain_ticket_links;
DROP TABLE IF EXISTS brain_ticket_comments;
DROP TABLE IF EXISTS brain_tickets;
DROP TABLE IF EXISTS brain_ticket_labels;
DROP TABLE IF EXISTS brain_ticket_statuses;
DROP TABLE IF EXISTS brain_ticket_counters;

DELETE FROM schema_migrations WHERE version = '0007_tickets';
