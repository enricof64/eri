-- Rollback of schema_plan_cf0.sql. Drops only what that file created; the other plan files are untouched.
DROP TABLE IF EXISTS finance.alert_state;
DROP TABLE IF EXISTS finance.cf_cache;
DROP INDEX IF EXISTS finance.account_role_person_idx;
DROP TABLE IF EXISTS finance.account_role;
ALTER TABLE finance.plan_setting DROP CONSTRAINT IF EXISTS plan_setting_period_mode_check;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS tz;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS quiet_to;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS quiet_from;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS notify_trend;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS big_expense_ratio_bp;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS irregular_cap_bp;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS min_runway_periods;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS reserve_lead_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS forecast_horizon_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS period_day;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS period_mode;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS cashflow_enabled;
