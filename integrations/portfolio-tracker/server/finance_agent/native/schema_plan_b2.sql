-- ERI Finance plan, slice B2 (SPEC 943.4, 943.7): limits and envelopes. Additive and idempotent; applied only with FINANCE_PLAN_ENABLED.
-- Rollback: schema_plan_b2_rollback.sql. `envelope_period.spent` is a CACHE recomputed from the transactions, never authoritative.
-- The model-only tables of schema.sql (finance.envelope, finance.envelope_period) are extended, not replaced.

ALTER TABLE finance.envelope ADD COLUMN IF NOT EXISTS person text NOT NULL DEFAULT '';
ALTER TABLE finance.envelope ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'flexible';
ALTER TABLE finance.envelope ADD COLUMN IF NOT EXISTS cap_amount numeric(16, 2);
ALTER TABLE finance.envelope ADD COLUMN IF NOT EXISTS protect boolean NOT NULL DEFAULT false;
ALTER TABLE finance.envelope ADD COLUMN IF NOT EXISTS position integer NOT NULL DEFAULT 0;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'envelope_kind_check') THEN
    ALTER TABLE finance.envelope ADD CONSTRAINT envelope_kind_check CHECK (kind IN ('fixed', 'flexible'));
  END IF;
END $$;
CREATE INDEX IF NOT EXISTS envelope_person_idx ON finance.envelope (person);
-- a month-specific target is a row of envelope_period; `override` marks it as set by the person (the others are cache rows)
ALTER TABLE finance.envelope_period ADD COLUMN IF NOT EXISTS override boolean NOT NULL DEFAULT false;

INSERT INTO finance.schema_version (version) VALUES (9432) ON CONFLICT DO NOTHING;
