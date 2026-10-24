-- 0011_trash.sql
--
-- The 30-day trash of tickets and ticket comments (SPEC §74). Deleting a ticket
-- or a comment now moves it to the trash: `deleted_at` / `deleted_by` are set and
-- every listing, search, feed, notification and sync skips the row; a restore
-- clears them; the daily purge (or «Svuota cestino») deletes the row for good,
-- with the cascades of 0007/0008/0010 (comments, links, events, attachments'
-- metadata, the tracker mapping and outbox).
--
-- * Four NULLABLE columns (a metadata-only ALTER, like 0006 and 0009): NULL = not
--   in the trash, so every existing row keeps its meaning. Older images select
--   named columns and never see these; on such an image a trashed row reads as
--   live again (see the rollback note).
-- * Two partial indexes, on the trashed rows only (the purge and the trash
--   listing); empty at creation, so they cost nothing on a live table.
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0011_trash.sql.

ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS deleted_by text;
ALTER TABLE brain_ticket_comments ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
ALTER TABLE brain_ticket_comments ADD COLUMN IF NOT EXISTS deleted_by text;

CREATE INDEX IF NOT EXISTS brain_tickets_trash_idx
    ON brain_tickets (deleted_at) WHERE deleted_at IS NOT NULL;
CREATE INDEX IF NOT EXISTS brain_ticket_comments_trash_idx
    ON brain_ticket_comments (deleted_at) WHERE deleted_at IS NOT NULL;
