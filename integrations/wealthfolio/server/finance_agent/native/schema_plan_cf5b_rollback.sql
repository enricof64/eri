-- Rollback of schema_plan_cf5b.sql: forgets the month window, the split and the expected sweep (every other setting stays). Safe to run twice.
ALTER TABLE finance.plan_setting DROP CONSTRAINT IF EXISTS plan_setting_activity_sweep_check;
ALTER TABLE finance.plan_setting DROP CONSTRAINT IF EXISTS plan_setting_month_mode_check;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS activity_sweep_cents;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS split_personal;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS month_mode;
