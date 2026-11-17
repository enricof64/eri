-- 0016_google_sync_state.sql
--
-- Sync-worker bookkeeping for the Google calendar mirror (SPEC §310): when the mirror last
-- compared Nextcloud with its own records, how many times in a row a calendar failed (backoff),
-- and the name last applied to the Nextcloud calendar.
--
-- Three nullable/defaulted columns on a table created by 0015 (not yet used by any other image).
-- IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0016_google_sync_state.sql.

ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS last_reconcile timestamptz;
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS fail_count integer NOT NULL DEFAULT 0;
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS nc_applied text NOT NULL DEFAULT '';
