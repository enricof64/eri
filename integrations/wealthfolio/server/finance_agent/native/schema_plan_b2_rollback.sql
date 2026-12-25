-- Rollback of schema_plan_b2.sql (SPEC 943.4). Limits created through the plan layer go with it (rows with a person); transactions are untouched. Safe to run twice.
DO $$
BEGIN
  -- guarded: a second run (the column is gone) must be a no-op, not an error
  IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'finance' AND table_name = 'envelope' AND column_name = 'person') THEN
    DELETE FROM finance.envelope WHERE person <> '';
  END IF;
END $$;
ALTER TABLE finance.envelope_period DROP COLUMN IF EXISTS override;
DROP INDEX IF EXISTS finance.envelope_person_idx;
ALTER TABLE finance.envelope DROP CONSTRAINT IF EXISTS envelope_kind_check;
ALTER TABLE finance.envelope DROP COLUMN IF EXISTS position;
ALTER TABLE finance.envelope DROP COLUMN IF EXISTS protect;
ALTER TABLE finance.envelope DROP COLUMN IF EXISTS cap_amount;
ALTER TABLE finance.envelope DROP COLUMN IF EXISTS kind;
ALTER TABLE finance.envelope DROP COLUMN IF EXISTS person;
DELETE FROM finance.schema_version WHERE version = 9432;
