-- ERI Finance cash flow, slice CF7 (docs/dev/eri-finance-cashflow.md 6.5, 9.5, 14.2): the person's alert knobs and what the trend alerts remember between runs.
-- Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED. Rollback: schema_plan_cf7_rollback.sql.
-- Rows hold ids, states and cents only: no description, merchant or account number.

CREATE SCHEMA IF NOT EXISTS finance;

ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS notify_reserve boolean NOT NULL DEFAULT false;
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS alert_short_days smallint NOT NULL DEFAULT 180 CHECK (alert_short_days BETWEEN 1 AND 400);
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS alert_watch_days smallint NOT NULL DEFAULT 90 CHECK (alert_watch_days BETWEEN 1 AND 400);
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS alert_final_days smallint NOT NULL DEFAULT 30 CHECK (alert_final_days BETWEEN 1 AND 400);
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS alert_last_days smallint NOT NULL DEFAULT 3 CHECK (alert_last_days BETWEEN 1 AND 400);
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS alert_daily_cap smallint NOT NULL DEFAULT 2 CHECK (alert_daily_cap BETWEEN 1 AND 10);
ALTER TABLE finance.plan_setting ADD COLUMN IF NOT EXISTS alert_repeat_days smallint NOT NULL DEFAULT 14 CHECK (alert_repeat_days BETWEEN 1 AND 90);

-- `last_status` is the status when the last notice went out (covered after a «back on track»); `last_threshold` the furthest threshold that notice reached
ALTER TABLE finance.alert_state ADD COLUMN IF NOT EXISTS last_threshold smallint;
ALTER TABLE finance.alert_state ADD COLUMN IF NOT EXISTS snoozed_until date;
