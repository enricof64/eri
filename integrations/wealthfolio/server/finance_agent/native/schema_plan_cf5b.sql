-- ERI Finance cash flow, slice CF5b (docs/dev/eri-finance-cashflow.md 3.8, 3.9, 23.5, 14.2): the person's choices of the month window, of the split of the personal pool and of the
-- expected sweep from a side activity. Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED, after schema_plan_cf0.sql (which created
-- `forecast_horizon_days`). Rollback: schema_plan_cf5b_rollback.sql. Numbers and switches only; no description, merchant or account number.

CREATE SCHEMA IF NOT EXISTS finance;

ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS month_mode text NOT NULL DEFAULT 'calendar';
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS split_personal boolean NOT NULL DEFAULT false;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS activity_sweep_cents bigint NOT NULL DEFAULT 0;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'plan_setting_month_mode_check') THEN
    ALTER TABLE finance.plan_setting ADD CONSTRAINT plan_setting_month_mode_check CHECK (month_mode IN ('calendar', 'pay_aligned'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'plan_setting_activity_sweep_check') THEN
    ALTER TABLE finance.plan_setting ADD CONSTRAINT plan_setting_activity_sweep_check CHECK (activity_sweep_cents >= 0);
  END IF;
END $$;
