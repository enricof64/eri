-- ERI Finance plan, slice B3 (SPEC 943.4, 943.6): rules, suggestions, the person's category overrides and their corrections.
-- Additive and idempotent. The old category_rule columns (scope, pattern, category, priority) keep working: a row without
-- `conditions` is read as a contains-match on `pattern`. Rollback: schema_plan_b3_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS person text;
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS conditions jsonb;
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT 'person';
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS mode text NOT NULL DEFAULT 'apply';
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS enabled boolean NOT NULL DEFAULT true;
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS hits integer NOT NULL DEFAULT 0;
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS last_hit date;
ALTER TABLE finance.category_rule ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'category_rule_origin_check') THEN
    ALTER TABLE finance.category_rule ADD CONSTRAINT category_rule_origin_check CHECK (origin IN ('person', 'learned', 'accepted_llm'));
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'category_rule_mode_check') THEN
    ALTER TABLE finance.category_rule ADD CONSTRAINT category_rule_mode_check CHECK (mode IN ('apply', 'ask'));
  END IF;
END $$;
CREATE INDEX IF NOT EXISTS category_rule_person_idx ON finance.category_rule (person);

CREATE TABLE IF NOT EXISTS finance.category_suggestion (
  person     text NOT NULL,
  tx_id      text NOT NULL,
  merchant_key text NOT NULL DEFAULT '',
  category   text NOT NULL,
  confidence numeric(4, 3) NOT NULL,
  model      text NOT NULL DEFAULT '',
  rationale  text NOT NULL DEFAULT '' CHECK (char_length(rationale) <= 200),
  state      text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'accepted', 'rejected', 'stale')),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, tx_id)
);

-- the person's own category on one movement (an OVERLAY: the transaction row is never rewritten, SPEC 943.2 principle 1)
CREATE TABLE IF NOT EXISTS finance.category_override (
  person   text NOT NULL,
  tx_id    text NOT NULL,
  category text NOT NULL,
  at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, tx_id)
);

-- corrections history: two contradicting corrections for one merchant key within 30 days turn its rule into «ask me»
CREATE TABLE IF NOT EXISTS finance.category_correction (
  id           bigserial PRIMARY KEY,
  person       text NOT NULL,
  merchant_key text NOT NULL,
  category     text NOT NULL,
  at           timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS category_correction_idx ON finance.category_correction (person, merchant_key, at);
