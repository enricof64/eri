-- Rollback of schema_plan_cf5.sql: drops only what that file created. A goal keeps its name, target and accounts (only the standing contribution is forgotten); the
-- manual debt minimums are forgotten. Safe to run twice.
DROP INDEX IF EXISTS finance.debt_terms_person_idx;
DROP TABLE IF EXISTS finance.debt_terms;
ALTER TABLE finance.goal DROP CONSTRAINT IF EXISTS goal_contribution_cents_check;
ALTER TABLE finance.goal DROP CONSTRAINT IF EXISTS goal_contribution_kind_check;
ALTER TABLE finance.goal DROP COLUMN IF EXISTS recurring_sid;
ALTER TABLE finance.goal DROP COLUMN IF EXISTS linked_envelope_id;
ALTER TABLE finance.goal DROP COLUMN IF EXISTS contribution_kind;
ALTER TABLE finance.goal DROP COLUMN IF EXISTS contribution_cents;
