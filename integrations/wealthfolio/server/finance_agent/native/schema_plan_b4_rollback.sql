-- Rollback of schema_plan_b4.sql. recurring_item keeps its original columns; rows made by the plan layer (person set) are removed. Safe to run twice.
DO $$
BEGIN
  -- guarded: a second run (the column is gone) must be a no-op, not an error
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'finance' AND table_name = 'recurring_item' AND column_name = 'person') THEN
    DELETE FROM finance.recurring_item WHERE person IS NOT NULL;
  END IF;
END $$;
DROP INDEX IF EXISTS finance.recurring_item_person_sid;
ALTER TABLE finance.recurring_item DROP CONSTRAINT IF EXISTS recurring_item_state_check;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS updated_at;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS direction;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS flags;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS user_label;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS origin;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS trial_until;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS price_history;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS state;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS first_seen;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS last_seen;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS last_amount;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS account_id;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS merchant_id;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS sid;
ALTER TABLE finance.recurring_item DROP COLUMN IF EXISTS person;
DROP TABLE IF EXISTS finance.merchant_lookup_day;
DROP TABLE IF EXISTS finance.merchant_lookup_cache;
DROP TABLE IF EXISTS finance.merchant_alias;
DROP TABLE IF EXISTS finance.merchant_profile;
