-- ERI Finance history import (SPEC §934): the map from the host workflow's account ids to native accounts.
-- Applied by `history.PgAliasStore.ensure_schema` with the OWNER role of the `finance` schema (never with the read-only
-- role of the legacy table). Idempotent: every statement is IF NOT EXISTS, safe to run at every start.
-- Rollback: DROP TABLE finance.account_alias (it holds ids only: no movement, no name, no number).
-- Imported movements are ordinary rows of finance.transaction with source = 'legacy:<provider>': to remove an import
-- (take a dump first) DELETE FROM finance.transaction WHERE account_id = '<id>' AND source LIKE 'legacy:%'.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.account_alias (
  system     text NOT NULL,                  -- 'wealthfolio': ref = the wrapper account id (= the host workflow's `wealthfolio_account_id`)
  ref        text NOT NULL,
  person     text NOT NULL,
  account_id text NOT NULL REFERENCES finance.account (id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (system, ref)
);
CREATE INDEX IF NOT EXISTS account_alias_account_idx ON finance.account_alias (account_id);

INSERT INTO finance.schema_version (version) VALUES (934) ON CONFLICT DO NOTHING;
