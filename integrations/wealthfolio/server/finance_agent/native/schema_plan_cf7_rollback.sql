-- Rollback of schema_plan_cf7.sql: drops only what that file added (the alert knobs go back to their defaults, the alert memory forgets thresholds and snoozes).
-- `alert_state` itself and the CF0 columns stay. Safe to run twice.
ALTER TABLE finance.alert_state DROP COLUMN IF EXISTS snoozed_until;
ALTER TABLE finance.alert_state DROP COLUMN IF EXISTS last_threshold;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS alert_repeat_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS alert_daily_cap;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS alert_last_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS alert_final_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS alert_watch_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS alert_short_days;
ALTER TABLE finance.plan_setting DROP COLUMN IF EXISTS notify_reserve;
