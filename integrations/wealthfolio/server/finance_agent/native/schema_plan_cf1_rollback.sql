-- Rollback of schema_plan_cf1.sql. Drops only what that file created; the other plan files are untouched.
DROP INDEX IF EXISTS finance.income_schedule_one_primary_idx;
DROP TABLE IF EXISTS finance.income_schedule;
