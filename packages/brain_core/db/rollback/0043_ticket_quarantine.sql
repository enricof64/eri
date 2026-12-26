-- rollback/0043_ticket_quarantine.sql — undo migrations/0043_ticket_quarantine.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0043_ticket_quarantine.sql
--
-- What is lost: the quarantine itself. Dropping the columns makes every quarantined (and dismissed) ticket and comment
-- visible to the agents again. Choose BEFORE running it:
--   * remove them for good (the default below): quarantined rows are deleted, comments first;
--   * or keep them and accept that they become visible: delete the two DELETE statements.
-- Roll the image back FIRST (or set TICKETS_SYNC_EXTERNAL=drop and wait for the next sync): an older image does not
-- know the column either.

DELETE FROM brain_ticket_comments WHERE quarantine IS NOT NULL;
DELETE FROM brain_tickets WHERE quarantine IS NOT NULL;

DROP INDEX IF EXISTS brain_ticket_comments_quarantine_idx;
DROP INDEX IF EXISTS brain_tickets_quarantine_idx;
ALTER TABLE brain_ticket_comments DROP COLUMN IF EXISTS quarantine;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS sync_gate;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS quarantine;

DELETE FROM schema_migrations WHERE version = '0043_ticket_quarantine';
