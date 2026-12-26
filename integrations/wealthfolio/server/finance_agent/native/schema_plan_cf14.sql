-- ERI Finance cash flow, slice CF14 (docs/dev/eri-finance-cashflow.md 23, 14.2): the activity ledger, a generic sub-ledger of a side activity (a let property, a freelance
-- job). Additive and idempotent, applied by the activity store only with FINANCE_PLAN_ENABLED. Rollback: schema_plan_cf14_rollback.sql. Per person; ids, keys, basis points and
-- cents only: no description, merchant or account number. Deviations from the sketch of 14.2, all additive: `side_activity_assign` carries `person` (one transaction belongs to at
-- most one activity of a person) and `side_activity_tax_rule.amount_cents` holds the amount of the interim `fixed_per_period` method. The sweep table (23.5) is a later slice.
-- The tables are `finance.side_activity*` because `finance.activity` is the portfolio journal (schema_portfolio.sql): nothing here creates, alters or drops it.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.side_activity (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  label       text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 80),
  kind        text NOT NULL DEFAULT 'other' CHECK (kind IN ('rental', 'self_employed', 'other')),
  state       text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'closed')),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS side_activity_person_idx ON finance.side_activity (person);

CREATE TABLE IF NOT EXISTS finance.side_activity_category (
  activity_id bigint NOT NULL REFERENCES finance.side_activity (id) ON DELETE CASCADE,
  key         text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 40),
  kind        text NOT NULL CHECK (kind IN ('income', 'cost', 'tax_reserve', 'capital')),
  PRIMARY KEY (activity_id, key)
);

CREATE TABLE IF NOT EXISTS finance.side_activity_assign (
  person      text NOT NULL,
  activity_id bigint NOT NULL REFERENCES finance.side_activity (id) ON DELETE CASCADE,
  tx_ref      text NOT NULL,
  category_key text NOT NULL DEFAULT '',
  PRIMARY KEY (person, tx_ref)
);
CREATE INDEX IF NOT EXISTS side_activity_assign_act_idx ON finance.side_activity_assign (activity_id);

CREATE TABLE IF NOT EXISTS finance.side_activity_tax_rule (
  activity_id  bigint PRIMARY KEY REFERENCES finance.side_activity (id) ON DELETE CASCADE,
  method       text NOT NULL DEFAULT 'none' CHECK (method IN ('none', 'percent_of_net', 'fixed_per_period', 'computed')),
  rate_bp      integer NOT NULL DEFAULT 0 CHECK (rate_bp BETWEEN 0 AND 10000),
  amount_cents bigint NOT NULL DEFAULT 0 CHECK (amount_cents >= 0),
  note         text NOT NULL DEFAULT ''
);
