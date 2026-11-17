-- 0017_google_twoway.sql
--
-- Two-way Google calendar sync (SPEC §310, second version): the identity map between a Google
-- event series and a Nextcloud object, the per-pair state, the granted scope set per feature and a
-- small conflict log.
--
-- Safe on a live database: NEW TABLES and ADD COLUMN IF NOT EXISTS with defaults only; nothing is
-- backfilled, older images ignore every new column. IDEMPOTENT. REVERSIBLE:
-- ../rollback/0017_google_twoway.sql. Every pair starts as it was: `sync_mode='readonly'`.

-- Which scopes the person actually granted for a feature (granular consent can drop some).
ALTER TABLE brain_google_features ADD COLUMN IF NOT EXISTS scopes text NOT NULL DEFAULT '';

-- Per mirrored calendar (a pair: Google calendar <-> the Nextcloud calendar the mirror created).
--   sync_mode      readonly = the original one-way mirror; twoway = identity-map engine
--   write_enabled  the person switched writes to Google on for THIS pair
--   dry_run        compute and report, write nothing (a newly enabled pair always starts here)
--   review_state   '' | needs_review (a sync that would delete too much is paused, never run silently)
--   approve_once   «Apply» pressed: the next run executes (once) what the last plan showed
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS sync_mode text NOT NULL DEFAULT 'readonly';
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS write_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS dry_run boolean NOT NULL DEFAULT true;
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS review_state text NOT NULL DEFAULT '';
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS approve_once boolean NOT NULL DEFAULT false;
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS last_plan jsonb NOT NULL DEFAULT '{}'::jsonb;   -- counts only
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS last_stats jsonb NOT NULL DEFAULT '{}'::jsonb;  -- counts only
ALTER TABLE brain_google_calendars ADD COLUMN IF NOT EXISTS cal_tz text NOT NULL DEFAULT '';

-- The identity map: one row per event SERIES (a recurring event and its exceptions are one
-- Nextcloud object). `base` is the canonical form both sides agreed on at the last sync and
-- `base_hash` its digest: «changed» always means «canonical form != base», never raw bytes.
CREATE TABLE IF NOT EXISTS brain_google_links (
    account_id   text NOT NULL,
    gcal_id      text NOT NULL,
    series_id    text NOT NULL,                      -- Google id of the master / single event
    nc_filename  text NOT NULL,
    nc_uid       text NOT NULL,
    origin       text NOT NULL DEFAULT 'google',     -- google | eri (created by us in Google from Nextcloud)
    g_etag       text NOT NULL DEFAULT '',
    g_updated    text NOT NULL DEFAULT '',
    nc_etag      text NOT NULL DEFAULT '',
    base_hash    text NOT NULL DEFAULT '',
    base         jsonb NOT NULL DEFAULT '{}'::jsonb,
    last_dir     text NOT NULL DEFAULT '',           -- g2n | n2g (ping-pong guard)
    flip_count   integer NOT NULL DEFAULT 0,
    fail_count   integer NOT NULL DEFAULT 0,           -- consecutive refusals by Google (quarantine at 2)
    quarantined  boolean NOT NULL DEFAULT false,
    synced       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, gcal_id, series_id),
    FOREIGN KEY (account_id, gcal_id) REFERENCES brain_google_calendars(account_id, gcal_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS brain_google_links_fn ON brain_google_links (account_id, gcal_id, nc_filename);

-- Conflicts and refusals, ids and kinds only (no event text), newest 50 per calendar are kept.
CREATE TABLE IF NOT EXISTS brain_google_conflicts (
    id          bigserial PRIMARY KEY,
    account_id  text NOT NULL,
    gcal_id     text NOT NULL,
    series_id   text NOT NULL,
    kind        text NOT NULL,                       -- conflict_google_won | conflict_nc_won | not_editable | delete_reverted | delete_vs_edit
    at          timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (account_id, gcal_id) REFERENCES brain_google_calendars(account_id, gcal_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS brain_google_conflicts_cal ON brain_google_conflicts (account_id, gcal_id, at DESC);
