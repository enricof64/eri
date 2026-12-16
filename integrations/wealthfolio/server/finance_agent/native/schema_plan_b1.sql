-- ERI Finance plan, slice B1 (SPEC 943.4, 943.5): the per-person plan switch and the reconciliation of own-account transfers.
-- Additive and idempotent (IF NOT EXISTS everywhere), applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED.
-- Rollback: schema_plan_b1_rollback.sql. Every row carries `person`; no description, merchant or account number is stored here.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.plan_setting (
  person                 text PRIMARY KEY,
  enabled                boolean NOT NULL DEFAULT false,
  transfers_auto         boolean NOT NULL DEFAULT false,
  buffer_mode            text NOT NULL DEFAULT 'months' CHECK (buffer_mode IN ('months', 'amount')),
  buffer_value           numeric(16, 2) NOT NULL DEFAULT 1,
  afford_include_variable boolean NOT NULL DEFAULT true,
  afford_include_reserve boolean NOT NULL DEFAULT false,
  week_start             smallint NOT NULL DEFAULT 1 CHECK (week_start IN (0, 1)),
  lookup_allowed         boolean NOT NULL DEFAULT false,
  require_cards          boolean NOT NULL DEFAULT false,
  updated_at             timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE finance.account ADD COLUMN IF NOT EXISTS is_card boolean NOT NULL DEFAULT false;
ALTER TABLE finance.account ADD COLUMN IF NOT EXISTS liquidity_role text;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'account_liquidity_role_check') THEN
    ALTER TABLE finance.account ADD CONSTRAINT account_liquidity_role_check
      CHECK (liquidity_role IS NULL OR liquidity_role IN ('spendable', 'reserve', 'excluded'));
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS finance.external_own_account (
  id                     bigserial PRIMARY KEY,
  person                 text NOT NULL,
  label                  text NOT NULL,
  kind                   text NOT NULL DEFAULT 'other',
  wealthfolio_account_id text,
  created_at             timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, label)
);

CREATE TABLE IF NOT EXISTS finance.transfer_link (
  id                   bigserial PRIMARY KEY,
  person               text NOT NULL,
  out_tx               text NOT NULL,
  in_tx                text,
  counterpart_account  text,
  kind                 text NOT NULL DEFAULT 'internal' CHECK (kind IN ('internal', 'card_payment', 'sweep', 'investment', 'external_own')),
  status               text NOT NULL CHECK (status IN ('auto', 'confirmed', 'rejected', 'undone', 'stale')),
  score                numeric(4, 3) NOT NULL DEFAULT 0,
  reason               jsonb NOT NULL DEFAULT '[]',
  amount_cents         bigint NOT NULL DEFAULT 0,   -- |outflow|, for the lists and for rule learning (no description is kept)
  out_account          text NOT NULL DEFAULT '',
  in_account           text NOT NULL DEFAULT '',
  out_day              date,
  in_day               date,
  fee_cents            integer NOT NULL DEFAULT 0,
  fx_rate              numeric(16, 8),
  fx_cost_cents        integer NOT NULL DEFAULT 0,
  decided_by           text NOT NULL DEFAULT 'engine' CHECK (decided_by IN ('engine', 'person', 'agent_card')),
  created_at           timestamptz NOT NULL DEFAULT now(),
  decided_at           timestamptz NOT NULL DEFAULT now(),
  CHECK (in_tx IS NOT NULL OR counterpart_account IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS transfer_link_person_idx ON finance.transfer_link (person, status);
-- a transaction is in at most ONE live link; remembered rejections and undos are not live
CREATE UNIQUE INDEX IF NOT EXISTS transfer_link_out_live ON finance.transfer_link (person, out_tx) WHERE status IN ('auto', 'confirmed');
CREATE UNIQUE INDEX IF NOT EXISTS transfer_link_in_live ON finance.transfer_link (person, in_tx) WHERE status IN ('auto', 'confirmed') AND in_tx IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS transfer_link_pair ON finance.transfer_link (person, out_tx, in_tx) WHERE in_tx IS NOT NULL;

CREATE TABLE IF NOT EXISTS finance.transfer_rule (
  id           bigserial PRIMARY KEY,
  person       text NOT NULL,
  account_a    text NOT NULL,
  account_b    text NOT NULL,
  text_pattern text,
  amount_cents integer,
  cadence      text,
  kind         text NOT NULL DEFAULT 'internal',
  origin       text NOT NULL DEFAULT 'learned' CHECK (origin IN ('learned', 'person')),
  confirmed_n  integer NOT NULL DEFAULT 0,
  review_only  boolean NOT NULL DEFAULT false,
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS transfer_rule_person_idx ON finance.transfer_rule (person);

INSERT INTO finance.schema_version (version) VALUES (943) ON CONFLICT DO NOTHING;
