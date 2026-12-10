-- 0030_google_drive.sql
--
-- Google Drive, read only (SPEC §862, connector plugin SPEC §848): the Drive folders a person linked
-- (optionally to a project) and what the last sync did. No secret here: the refresh token stays sealed in
-- brain_google_accounts. «Drive access» itself is one more row of brain_google_features
-- (`drive_readonly`), no DDL.
--
-- Safe on a live database: ONE NEW TABLE, nothing backfilled, older images ignore it. IDEMPOTENT.
-- REVERSIBLE: ../rollback/0030_google_drive.sql.

CREATE TABLE IF NOT EXISTS brain_google_drive_folders (
    account_id   text NOT NULL REFERENCES brain_google_accounts(id) ON DELETE CASCADE,
    folder_id    text NOT NULL,                       -- the Drive file id of the folder
    user_id      text NOT NULL,                       -- the person who linked it (always the account's owner)
    name         text NOT NULL DEFAULT '',            -- the folder's name at link time (a label, not a path)
    project      text NOT NULL DEFAULT '',            -- project slug the folder is linked to ('' = none)
    created      timestamptz NOT NULL DEFAULT now(),
    last_sync    timestamptz,
    sync_state   text NOT NULL DEFAULT '',            -- '' (never) | ok | error | needs_reauth
    last_error   text NOT NULL DEFAULT '',            -- a stable code, never Google's body
    file_count   integer NOT NULL DEFAULT 0,          -- files seen under the folder
    indexed      integer NOT NULL DEFAULT 0,          -- files that went into the search index
    PRIMARY KEY (account_id, folder_id)
);
CREATE INDEX IF NOT EXISTS brain_google_drive_folders_user_idx ON brain_google_drive_folders (user_id);
