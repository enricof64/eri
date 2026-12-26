-- ERI Finance cash flow, slice CF5 (docs/dev/eri-finance-cashflow.md 3.2, 3.8, 14.2, Appendix A): what the spendable amount needs about goals and debts. Additive and
-- idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED, after the base schema. `finance.goal` gains the standing contribution (cents) and its
-- rhythm; `recurring_sid` (a deviation from 14.2, which has no such column) says which recurring item IS the standing order, so a contribution counts once, in G and not
-- also in R (3.4). `finance.debt_terms` is the person's manual entry of a debt's minimum (A.2.1); a debt that has a liability record (§922) is read from there. No FK to
-- the goal or the liability: a wrapper liability is a provider id. Rollback: schema_plan_cf5_rollback.sql. Person-scoped; ids, labels and cents only.

CREATE SCHEMA IF NOT EXISTS finance;

ALTER TABLE finance.goal ADD COLUMN IF NOT EXISTS contribution_cents bigint;
ALTER TABLE finance.goal ADD COLUMN IF NOT EXISTS contribution_kind text;
ALTER TABLE finance.goal ADD COLUMN IF NOT EXISTS linked_envelope_id bigint;
ALTER TABLE finance.goal ADD COLUMN IF NOT EXISTS recurring_sid text;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'goal_contribution_kind_check') THEN
    ALTER TABLE finance.goal ADD CONSTRAINT goal_contribution_kind_check CHECK (contribution_kind IS NULL OR contribution_kind IN ('per_payday', 'per_month'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'goal_contribution_cents_check') THEN
    ALTER TABLE finance.goal ADD CONSTRAINT goal_contribution_cents_check CHECK (contribution_cents IS NULL OR contribution_cents >= 0);
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS finance.debt_terms (
  id                bigserial PRIMARY KEY,
  person            text NOT NULL,
  label             text NOT NULL DEFAULT '',
  kind              text NOT NULL DEFAULT 'other',
  apr_bp            integer NOT NULL DEFAULT 0 CHECK (apr_bp >= 0),
  min_payment_cents bigint NOT NULL CHECK (min_payment_cents >= 0),
  due_day           smallint CHECK (due_day IS NULL OR due_day BETWEEN 1 AND 31),
  balance_cents     bigint CHECK (balance_cents IS NULL OR balance_cents >= 0),
  liability_id      text,
  recurring_sid     text,
  state             text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'closed')),
  updated_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS debt_terms_person_idx ON finance.debt_terms (person);
