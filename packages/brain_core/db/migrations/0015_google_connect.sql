-- 0015_google_connect.sql
--
-- «Connect Google» (SPEC: Google calendar mirror): a person links one or more Google
-- accounts and mirrors their calendars, read-only, into their own Nextcloud.
--
-- What it does, and why it is safe on a live database:
--
-- * NEW TABLES ONLY. No ALTER of an existing table, no backfill; older images never
--   read them. IDEMPOTENT (IF NOT EXISTS).
-- * Refresh tokens and the account e-mail live ONLY in `brain_google_accounts.secrets`,
--   sealed by brain_core.connector_crypto (AES-256-GCM, AAD = person + `google:<id>` +
--   field), so key rotation (`connector_crypto rotate`) covers them. They are never
--   written to `brain_user_services`, whose generic routes a person's token may edit.
-- * REVERSIBLE: ../rollback/0015_google_connect.sql drops exactly these tables.
--
-- Model: one grant per (person, Google account `sub`). `scopes` is what Google granted
-- (incremental authorization adds to it). A *feature* (calendar_mirror today, mail
-- later) is a row in brain_google_features: it names the scope set it needs.

CREATE TABLE IF NOT EXISTS brain_google_accounts (
    id           text PRIMARY KEY,                 -- 'g' + 12 hex, never derived from the e-mail
    user_id      text NOT NULL,
    sub          text NOT NULL,                    -- Google's stable account id
    secrets      jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {refresh_token, email_secret}, sealed
    scopes       text NOT NULL DEFAULT '',
    needs_reauth boolean NOT NULL DEFAULT false,
    reauth_reason text NOT NULL DEFAULT '',
    reauth_notified boolean NOT NULL DEFAULT false,
    created      timestamptz NOT NULL DEFAULT now(),
    updated      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, sub)
);

CREATE TABLE IF NOT EXISTS brain_google_features (
    account_id  text NOT NULL REFERENCES brain_google_accounts(id) ON DELETE CASCADE,
    feature     text NOT NULL,                     -- 'calendar_mirror' (later 'mail')
    enabled     boolean NOT NULL DEFAULT true,
    PRIMARY KEY (account_id, feature)
);

-- Single-use OAuth state. Only the SHA-256 of the state is stored.
CREATE TABLE IF NOT EXISTS brain_google_oauth_states (
    state_hash  text PRIMARY KEY,
    user_id     text NOT NULL,
    verifier    text NOT NULL,                     -- PKCE code_verifier
    features    text NOT NULL DEFAULT 'calendar_mirror',
    account_id  text NOT NULL DEFAULT '',           -- incremental authorization of an existing account
    created     timestamptz NOT NULL DEFAULT now()
);

-- One row per Google calendar offered by an account. `selected` is the person's choice;
-- `nc_href` / `sync_token` / `state` are written ONLY by the sync worker.
-- No foreign key to the account: «Disconnect, and remove the mirrored calendars» deletes the
-- account (and its tokens) at once while the worker still has Nextcloud calendars to delete.
CREATE TABLE IF NOT EXISTS brain_google_calendars (
    user_id      text NOT NULL,
    account_id   text NOT NULL,
    gcal_id      text NOT NULL,
    summary      text NOT NULL DEFAULT '',
    cal_role     text NOT NULL DEFAULT '',
    is_primary   boolean NOT NULL DEFAULT false,
    selected     boolean NOT NULL DEFAULT false,
    nc_name      text NOT NULL DEFAULT '',          -- display name of the mirror calendar
    nc_href      text NOT NULL DEFAULT '',          -- the calendar WE created (worker only)
    sync_token   text NOT NULL DEFAULT '',
    last_sync    timestamptz,
    next_sync    timestamptz NOT NULL DEFAULT now(),
    last_error   text NOT NULL DEFAULT '',
    event_count  integer NOT NULL DEFAULT 0,
    sync_requested boolean NOT NULL DEFAULT false,
    removing     boolean NOT NULL DEFAULT false,    -- delete the mirror calendar, then the row
    lease_until  timestamptz,
    PRIMARY KEY (account_id, gcal_id)
);

-- Google events as last received (needed to rebuild a whole series when only one
-- exception changed), and what was pushed to Nextcloud.
CREATE TABLE IF NOT EXISTS brain_google_events (
    account_id  text NOT NULL,
    gcal_id     text NOT NULL,
    event_id    text NOT NULL,
    series_id   text NOT NULL,
    data        jsonb NOT NULL,
    PRIMARY KEY (account_id, gcal_id, event_id),
    FOREIGN KEY (account_id, gcal_id) REFERENCES brain_google_calendars(account_id, gcal_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS brain_google_events_series ON brain_google_events (account_id, gcal_id, series_id);

CREATE TABLE IF NOT EXISTS brain_google_pushed (
    account_id  text NOT NULL,
    gcal_id     text NOT NULL,
    series_id   text NOT NULL,
    filename    text NOT NULL,
    etag        text NOT NULL DEFAULT '',
    ics_hash    text NOT NULL DEFAULT '',
    PRIMARY KEY (account_id, gcal_id, series_id),
    FOREIGN KEY (account_id, gcal_id) REFERENCES brain_google_calendars(account_id, gcal_id) ON DELETE CASCADE
);
