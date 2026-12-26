-- ERI Finance plan, slice B4 (SPEC 943.4, 943.8): merchant knowledge, the person's definitions, the promoted recurring_item.
-- Additive and idempotent. Rollback: schema_plan_b4_rollback.sql. The old recurring_item columns are kept and filled.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.merchant_profile (
  id            bigserial PRIMARY KEY,
  person        text NOT NULL,
  name          text NOT NULL,
  kind          text NOT NULL DEFAULT 'other' CHECK (kind IN ('subscription', 'utility', 'retail', 'food', 'transport', 'health', 'insurance', 'finance', 'other')),
  what_it_is    text NOT NULL DEFAULT '',
  service_group text,
  category      text,
  url           text,
  sources       jsonb NOT NULL DEFAULT '[]',
  origin        text NOT NULL DEFAULT 'person' CHECK (origin IN ('person', 'web', 'llm')),
  confidence    numeric(4, 3) NOT NULL DEFAULT 1,
  confirmed_by  text,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS merchant_profile_person_idx ON finance.merchant_profile (person);

CREATE TABLE IF NOT EXISTS finance.merchant_alias (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  key         text NOT NULL,
  match       jsonb NOT NULL DEFAULT '{}',
  merchant_id bigint NOT NULL REFERENCES finance.merchant_profile (id) ON DELETE CASCADE,
  origin      text NOT NULL DEFAULT 'person' CHECK (origin IN ('person', 'web')),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS merchant_alias_person_idx ON finance.merchant_alias (person, key);

-- GLOBAL, keyed only by the normalised merchant name: no person, amount, account or date (SPEC 943.4, 943.12)
CREATE TABLE IF NOT EXISTS finance.merchant_lookup_cache (
  key        text PRIMARY KEY,
  result     jsonb NOT NULL,
  sources    jsonb NOT NULL DEFAULT '[]',
  fetched_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS finance.merchant_lookup_day (
  day date PRIMARY KEY,
  n   integer NOT NULL DEFAULT 0
);

ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS person text;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS sid text;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS merchant_id bigint;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS account_id text;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS last_amount numeric(16, 2);
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS last_seen date;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS first_seen date;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS state text NOT NULL DEFAULT 'candidate';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS price_history jsonb NOT NULL DEFAULT '[]';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS trial_until date;
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT 'detected';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS user_label text NOT NULL DEFAULT '';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS flags jsonb NOT NULL DEFAULT '{}';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS direction text NOT NULL DEFAULT 'out';
ALTER TABLE finance.recurring_item ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'recurring_item_state_check') THEN
    ALTER TABLE finance.recurring_item ADD CONSTRAINT recurring_item_state_check CHECK (state IN ('candidate', 'active', 'paused', 'ended', 'dismissed'));
  END IF;
END $$;
CREATE UNIQUE INDEX IF NOT EXISTS recurring_item_person_sid ON finance.recurring_item (person, sid) WHERE sid IS NOT NULL;
