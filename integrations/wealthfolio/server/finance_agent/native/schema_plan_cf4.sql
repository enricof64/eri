-- ERI Finance cash flow, slice CF4 (docs/dev/eri-finance-cashflow.md 5, 6, 14.2): what the annual detector and the person's edits settle about a recurring item,
-- in the item's own columns, and the earmarks of a reserve. Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED, after the
-- B4 file. Amounts are whole cents (`bigint`, like every other cent column of this layer). `cadence` is free text and has no CHECK (checked: schema.sql and
-- schema_plan_b4.sql), so the new values `annual`, `semiannual` and `irregular` need no migration; no constraint is added to it. The existing `flags` keep
-- being written next to these columns, so a rollback loses nothing. Rollback: schema_plan_cf4_rollback.sql. Person-scoped; ids and cents only.

CREATE SCHEMA IF NOT EXISTS finance;

ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS amount_low bigint;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS amount_high bigint;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS season_month smallint;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS season_day smallint;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS drift_bp integer;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS annualised bigint;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS reserve_mode text NOT NULL DEFAULT 'none';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS kind_signal text;
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'recurring_item_reserve_mode_check') THEN
    ALTER TABLE finance.recurring_item ADD CONSTRAINT recurring_item_reserve_mode_check CHECK (reserve_mode IN ('none', 'sinking', 'smoothed'));
  END IF;
END $$;

-- virtual funding is the default (nothing stored); an earmark says «this much of that savings account is for this reserve» (6.4). ERI never moves the money.
CREATE TABLE IF NOT EXISTS finance.reserve_earmark (
  id            bigserial PRIMARY KEY,
  person        text NOT NULL,
  item_sid      text NOT NULL,
  account_id    text NOT NULL,
  amount_cents  bigint NOT NULL CHECK (amount_cents > 0),
  updated_at    timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, item_sid, account_id)
);
CREATE INDEX IF NOT EXISTS reserve_earmark_person_idx ON finance.reserve_earmark (person);
