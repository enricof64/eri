-- Rollback of schema_plan_cf4.sql: drops only what that file created. The values of the new item columns are also kept in `flags` (written next to them), so
-- the detector's range, season and drift survive; a reserve switched on is forgotten (the item stays, with no reserve), and so are the earmarks. Safe to run twice.
DROP INDEX IF EXISTS finance.reserve_earmark_person_idx;
DROP TABLE IF EXISTS finance.reserve_earmark;
ALTER TABLE finance.recurring_item DROP CONSTRAINT IF EXISTS recurring_item_reserve_mode_check;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS kind_signal;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS reserve_mode;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS annualised;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS drift_bp;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS season_day;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS season_month;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS amount_high;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS amount_low;
