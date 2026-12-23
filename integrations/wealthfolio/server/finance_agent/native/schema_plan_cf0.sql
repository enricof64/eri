-- ERI Finance cash flow, slice CF0 (docs/dev/eri-finance-cashflow.md 3.9, 14.2): the person's cash-flow switch and knobs, the account role
-- overlay, and the derived caches. Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED.
-- Rollback: schema_plan_cf0_rollback.sql. Every row carries `person`; no description, merchant or account number is stored here.
-- `finance.account.liquidity_role` is NEVER written by this layer: a role is resolved at read time (3.9).

CREATE SCHEMA IF NOT EXISTS finance;

ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS cashflow_enabled boolean NOT NULL DEFAULT false;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS period_mode text NOT NULL DEFAULT 'auto';
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS period_day smallint;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS forecast_horizon_days smallint NOT NULL DEFAULT 90;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS reserve_lead_days smallint NOT NULL DEFAULT 60;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS min_runway_periods smallint NOT NULL DEFAULT 3;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS irregular_cap_bp smallint NOT NULL DEFAULT 1500;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS big_expense_ratio_bp smallint NOT NULL DEFAULT 5000;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS notify_trend boolean NOT NULL DEFAULT false;
-- text with a CHECK (no time cast in the statements): HH:MM, the same pattern as plan/settings.clean()
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS quiet_from text NOT NULL DEFAULT '21:00' CHECK (quiet_from ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$');
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS quiet_to text NOT NULL DEFAULT '08:00' CHECK (quiet_to ~ '^([01][0-9]|2[0-3]):[0-5][0-9]$');
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS tz text;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'plan_setting_period_mode_check') THEN
    ALTER TABLE finance.plan_setting ADD CONSTRAINT plan_setting_period_mode_check CHECK (period_mode IN ('auto', 'manual_day', 'calendar_month'));
  END IF;
END $$;

-- one role per account per person (a joint account has one row per holder); an overlay, never a fact
CREATE TABLE IF NOT EXISTS finance.account_role (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  account_id  text NOT NULL,
  role        text NOT NULL CHECK (role IN ('income', 'spending', 'shared_household', 'side_activity', 'savings', 'other')),
  pool        text,
  activity_id bigint,
  origin      text NOT NULL DEFAULT 'person' CHECK (origin IN ('detected', 'person')),
  confidence  numeric(4, 3),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, account_id)
);
CREATE INDEX IF NOT EXISTS account_role_person_idx ON finance.account_role (person);

-- derived and droppable: holds no fact
CREATE TABLE IF NOT EXISTS finance.cf_cache (
  person             text NOT NULL,
  kind               text NOT NULL,
  input_hash         text NOT NULL,
  seed               bigint,
  computed_at        timestamptz NOT NULL DEFAULT now(),
  expires_at         timestamptz,
  result             jsonb NOT NULL,
  opening_safe_cents bigint,
  PRIMARY KEY (person, kind, input_hash)
);

-- idempotence of the trend alerts (9.5): the last status and send time per item
CREATE TABLE IF NOT EXISTS finance.alert_state (
  person            text NOT NULL,
  item_ref          text NOT NULL,
  last_status       text NOT NULL,
  last_sent_at      timestamptz,
  last_margin_cents bigint,
  PRIMARY KEY (person, item_ref)
);
