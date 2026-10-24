-- rollback/0011_trash.sql — undo migrations/0011_trash.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0011_trash.sql
--
-- What is lost: the trash itself. Choose BEFORE running it:
--   * empty it for good (the default below): the trashed tickets and comments are
--     deleted, as the purge would have done at the end of their 30 days;
--   * or put everything back: replace the two DELETEs with
--       UPDATE brain_tickets SET deleted_at = NULL, deleted_by = NULL;
--       UPDATE brain_ticket_comments SET deleted_at = NULL, deleted_by = NULL;
-- Dropping the columns without one of the two would bring every trashed row back
-- silently. Run it BEFORE rollback/0010, 0008 and 0007 if those must go too.

DELETE FROM brain_ticket_comments WHERE deleted_at IS NOT NULL;
DELETE FROM brain_tickets WHERE deleted_at IS NOT NULL;

DROP INDEX IF EXISTS brain_ticket_comments_trash_idx;
DROP INDEX IF EXISTS brain_tickets_trash_idx;
ALTER TABLE brain_ticket_comments DROP COLUMN IF EXISTS deleted_by;
ALTER TABLE brain_ticket_comments DROP COLUMN IF EXISTS deleted_at;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS deleted_by;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS deleted_at;

DELETE FROM schema_migrations WHERE version = '0011_trash';
