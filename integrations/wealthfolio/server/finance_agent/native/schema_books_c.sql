-- ERI Finance books, slice C (docs/dev/eri-finance-settings.md section 3.4): the person's OWN attribution of the spending of a joint account
-- (their percentage, per account and optionally per category), with its history. Additive and idempotent. No existing table is altered.
-- Rollback: schema_books_c_rollback.sql. A row is private to its person: nothing here is ever shown to the other holder of the account.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.attribution_param (
  id            bigserial PRIMARY KEY,
  person        text NOT NULL,
  account_id    text NOT NULL,
  category      text NOT NULL DEFAULT '',          -- '' = every category of the account
  percent       numeric(7, 4) NOT NULL CHECK (percent >= 0 AND percent <= 100),
  valid_from    date NOT NULL,
  valid_to      date,                              -- exclusive end; NULL = open
  set_at        timestamptz NOT NULL DEFAULT now(),
  superseded_by bigint,
  CHECK (valid_to IS NULL OR valid_to > valid_from)
);
CREATE INDEX IF NOT EXISTS attribution_param_person_idx ON finance.attribution_param (person, account_id);
-- one OPEN row per (person, account, category): two concurrent changes cannot both stay open
CREATE UNIQUE INDEX IF NOT EXISTS attribution_param_open ON finance.attribution_param (person, account_id, category) WHERE valid_to IS NULL;

INSERT INTO finance.schema_version (version) VALUES (972) ON CONFLICT DO NOTHING;
