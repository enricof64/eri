-- ERI Finance native portfolio: the per-person investment source and its audit trail (SPEC 942.11, slice P6).
-- Separate from the bank-data source of SPEC 924/937 (`finance.person_setting`): a person may be native for banking and still on
-- the wrapper for investments. Applied after schema_portfolio.sql, only when FINANCE_NATIVE_ENABLED and FINANCE_PORTFOLIO_ENABLED
-- are both on, by the OWNER role of schema `finance`. Idempotent: every statement is IF NOT EXISTS.
-- Rollback: schema_portfolio_switch_rollback.sql. Holds no amount, no name and no secret: a person id, two words and a short note.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.portfolio_setting (
  person          text PRIMARY KEY,
  source          text NOT NULL CHECK (source IN ('wrapper', 'native')),
  previous_source text CHECK (previous_source IN ('wrapper', 'native')),
  state           text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'preparing', 'failed')),
  override        boolean NOT NULL DEFAULT false,
  chosen_at       timestamptz NOT NULL DEFAULT now(),
  note            text NOT NULL DEFAULT ''
);

-- append-only: the store has no UPDATE or DELETE statement for it
CREATE TABLE IF NOT EXISTS finance.portfolio_audit (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  at          timestamptz NOT NULL DEFAULT now(),
  kind        text NOT NULL CHECK (kind IN ('switch', 'override', 'revert', 'export')),
  from_source text,
  to_source   text,
  note        text NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS portfolio_audit_person ON finance.portfolio_audit (person, at DESC);
