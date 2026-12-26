-- ERI Finance cash flow, slice CF1 (docs/dev/eri-finance-cashflow.md 3.1, 4, 14.2): the income schedule the person confirmed, i.e. the stream
-- that defines the pay period. Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED.
-- Rollback: schema_plan_cf1_rollback.sql. A row holds a stream id (a hash), the account and the rule: no merchant text, no description, no amount.
-- The account role overlay itself is `finance.account_role` of CF0.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.income_schedule (
  id            bigserial PRIMARY KEY,
  person        text NOT NULL,
  stream_id     text NOT NULL,
  account_id    text NOT NULL,
  rule_kind     text NOT NULL CHECK (rule_kind IN ('day_of_month', 'last_business_day', 'nth_weekday', 'every_n_weeks', 'shifted', 'irregular')),
  anchor        jsonb NOT NULL DEFAULT '{}'::jsonb,
  jitter_days   smallint NOT NULL DEFAULT 0 CHECK (jitter_days >= 0),
  confidence_bp smallint CHECK (confidence_bp BETWEEN 0 AND 10000),
  is_primary    boolean NOT NULL DEFAULT false,
  origin        text NOT NULL DEFAULT 'person' CHECK (origin IN ('detected', 'person')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, stream_id)
);
-- at most one primary stream per person: it defines the period boundary (4.3)
CREATE UNIQUE INDEX IF NOT EXISTS income_schedule_one_primary_idx ON finance.income_schedule (person) WHERE is_primary;
