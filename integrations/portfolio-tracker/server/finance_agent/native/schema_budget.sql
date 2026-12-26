-- ERI Finance call budget (SPEC §932): what ERI asked each bank connection, per day. Counts and codes only: never a payload,
-- a URL, a token or an account number. Applied by `budget.PgLedger.ensure_schema` (idempotent), by the same role as schema.sql.
-- Rollback: schema_budget_rollback.sql (drops the tables below; the bank-side allowance is not affected).

CREATE SCHEMA IF NOT EXISTS finance;

-- one row per connection, account, day and endpoint: the count of requests made (reserved BEFORE the call)
CREATE TABLE IF NOT EXISTS finance.call_ledger (
  connection_id text NOT NULL,
  account_uid   text NOT NULL,
  day           date NOT NULL,
  endpoint      text NOT NULL,
  n             integer NOT NULL DEFAULT 0 CHECK (n >= 0),
  last_status   text NOT NULL DEFAULT '',
  last_call_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (connection_id, account_uid, day, endpoint)
);

-- complete sync runs per account and day (a second run the same day is a no-op)
CREATE TABLE IF NOT EXISTS finance.call_run (
  connection_id text NOT NULL,
  account_uid   text NOT NULL,
  day           date NOT NULL,
  n             integer NOT NULL DEFAULT 0,
  PRIMARY KEY (connection_id, account_uid, day)
);

-- a 429 blocks the whole connection until this instant (survives restarts and `docker exec`)
CREATE TABLE IF NOT EXISTS finance.call_block (
  connection_id text PRIMARY KEY,
  blocked_until timestamptz NOT NULL,
  reason        text NOT NULL DEFAULT ''
);

-- the per-connection policy (ConnectionPolicy.to_dict)
CREATE TABLE IF NOT EXISTS finance.connection_policy (
  connection_id text PRIMARY KEY,
  policy        jsonb NOT NULL,
  updated_at    timestamptz NOT NULL DEFAULT now()
);

-- banks known to allow one session per user: ERI never starts a new authorisation for them (it would expire the live session)
CREATE TABLE IF NOT EXISTS finance.bank_flag (
  provider       text NOT NULL,
  institution_id text NOT NULL,
  one_session    boolean NOT NULL DEFAULT false,
  PRIMARY KEY (provider, institution_id)
);

-- per-account references kept at link/adoption time, so a later run needs no `details` call; salted/hashed, not reversible
CREATE TABLE IF NOT EXISTS finance.account_ref (
  connection_id text NOT NULL,
  account_uid   text NOT NULL,
  kind          text NOT NULL,                  -- 'raw_ref' (the raw ledger's account_ref) | 'identification_hash'
  ref           text NOT NULL,
  PRIMARY KEY (connection_id, account_uid, kind)
);
