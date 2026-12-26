-- ERI Finance native -> wrapper feed (SPEC §935): bookkeeping and audit trail of the unattended Wealthfolio push.
-- Applied by FeedStore.ensure_schema() with the OWNER role of schema `finance`, only when FINANCE_LEGACY_FEED is on.
-- Idempotent: every statement is IF NOT EXISTS. Rollback: schema_feed_rollback.sql. Does NOT touch the operator's
-- `raw_transactions` table and does not create the account alias table (that one belongs to the history import).

CREATE SCHEMA IF NOT EXISTS finance;

-- explicit opt-in: a person whose native movements may be written into THEIR Wealthfolio without an approval card
CREATE TABLE IF NOT EXISTS finance.feed_optin (
  person     text PRIMARY KEY,
  granted_at timestamptz NOT NULL DEFAULT now(),
  note       text NOT NULL DEFAULT ''
);

-- what was written (or found already there): the idempotency ledger. `fingerprint` is the native transaction id.
CREATE TABLE IF NOT EXISTS finance.feed_push (
  wrapper_account_id text NOT NULL,
  fingerprint        text NOT NULL,
  activity_id        text NOT NULL DEFAULT '',
  outcome            text NOT NULL CHECK (outcome IN ('pushed', 'tagged', 'collision', 'duplicate')),
  booked_on          date NOT NULL,
  recorded_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (wrapper_account_id, fingerprint)
);

-- append-only audit trail: one row per push, skip, failure, grant and revoke. Never an amount, a description or a name.
CREATE TABLE IF NOT EXISTS finance.feed_audit (
  id                 bigserial PRIMARY KEY,
  at                 timestamptz NOT NULL DEFAULT now(),
  run_id             text NOT NULL DEFAULT '',
  person             text NOT NULL DEFAULT '',
  action             text NOT NULL CHECK (action IN ('push', 'skip', 'fail', 'grant', 'revoke')),
  wrapper_account_id text NOT NULL DEFAULT '',
  fingerprint        text NOT NULL DEFAULT '',
  activity_id        text NOT NULL DEFAULT '',
  detail             text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS feed_audit_at ON finance.feed_audit (at);
