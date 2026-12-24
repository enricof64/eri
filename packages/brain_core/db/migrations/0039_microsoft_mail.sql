-- 0039_microsoft_mail.sql
--
-- «Connect Microsoft» for ERI Mail (roadmap slice M7): a person links an Outlook.com / Microsoft 365 mailbox through the
-- Microsoft identity platform (OAuth 2.0: authorization code + PKCE, or the device code flow), and ERI reads and sends over
-- IMAP/SMTP with XOAUTH2. Same shape and same rules as 0015 (Google):
--
-- * NEW TABLES ONLY. No ALTER of an existing table, no backfill; older images never read them. IDEMPOTENT (IF NOT EXISTS).
-- * The refresh token and the account e-mail live ONLY in `brain_microsoft_accounts.secrets`, sealed by
--   brain_core.connector_crypto (AES-256-GCM, AAD = person + `microsoft:<id>` + field), so key rotation covers them.
-- * A pending sign-in is a row in `brain_microsoft_oauth_states`: only the SHA-256 of the state / flow id is stored; the
--   device code of a device flow is sealed (`sealed`) and never leaves the server.
-- * REVERSIBLE: ../rollback/0039_microsoft_mail.sql drops exactly these tables.

CREATE TABLE IF NOT EXISTS brain_microsoft_accounts (
    id           text PRIMARY KEY,                 -- 'm' + 12 hex, never derived from the e-mail
    user_id      text NOT NULL,
    sub          text NOT NULL,                    -- '<tenant id>:<object id>': Microsoft's stable account id
    secrets      jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {refresh_token, email_secret}, sealed
    scopes       text NOT NULL DEFAULT '',         -- what Microsoft granted so far (consent is incremental)
    needs_reauth boolean NOT NULL DEFAULT false,
    reauth_reason text NOT NULL DEFAULT '',
    created      timestamptz NOT NULL DEFAULT now(),
    updated      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, sub)
);

CREATE TABLE IF NOT EXISTS brain_microsoft_oauth_states (
    state_hash  text PRIMARY KEY,
    user_id     text NOT NULL,
    kind        text NOT NULL DEFAULT 'code',      -- 'code' (authorization code + PKCE) | 'device'
    verifier    text NOT NULL DEFAULT '',          -- PKCE code_verifier ('code' only)
    sealed      jsonb NOT NULL DEFAULT '{}'::jsonb,   -- {device_code}, sealed ('device' only)
    features    text NOT NULL DEFAULT 'mail_imap',
    account_id  text NOT NULL DEFAULT '',          -- incremental consent on an existing account
    interval_s  integer NOT NULL DEFAULT 5,        -- the polling interval Microsoft asked for
    next_poll   timestamptz NOT NULL DEFAULT now(),
    expires     timestamptz NOT NULL DEFAULT now() + interval '15 minutes',
    created     timestamptz NOT NULL DEFAULT now()
);
