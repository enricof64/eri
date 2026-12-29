-- ERI Finance native portfolio: who chose an instrument's kind and asset class (taxonomy, SPEC 942.7).
-- '' = never classified on purpose (a rule may propose), 'auto' = proposed by the deterministic rules and stored,
-- 'manual' = chosen by the person: no import, rule or reclassify run ever changes it.
-- Applied right after schema_portfolio_scale.sql by the same OWNER role. Idempotent (IF NOT EXISTS), additive (every existing row
-- gets '' = no change), holds a word only: no amount, no name.
-- Rollback: schema_portfolio_class_rollback.sql (roll the CODE back first: it reads and writes this column).
ALTER TABLE finance.instrument ADD COLUMN IF NOT EXISTS class_source text NOT NULL DEFAULT '';
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'instrument_class_source_check') THEN
    ALTER TABLE finance.instrument ADD CONSTRAINT instrument_class_source_check CHECK (class_source IN ('', 'auto', 'manual'));
  END IF;
END
$$;
