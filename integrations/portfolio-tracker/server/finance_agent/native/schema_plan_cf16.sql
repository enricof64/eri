-- ERI Finance cash flow, slice CF16 (docs/dev/eri-finance-cashflow.md 25.1, 25.2, 14.2): the income model, first slice: income sources, their versions and components, and
-- the shares of a shared source. Additive and idempotent, applied by the income store only with FINANCE_PLAN_ENABLED. Rollback: schema_plan_cf16_rollback.sql.
-- Per person; ids, kinds, basis points and cents only: no employer name, no document text (the documents, their extracted fields and the reimbursement links are later slices).
-- A version is never edited: a raise adds a version with its `valid_from`.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.income_source (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  label       text NOT NULL CHECK (char_length(label) BETWEEN 1 AND 80),
  kind        text NOT NULL DEFAULT 'employer' CHECK (kind IN ('employer', 'side_activity', 'benefit', 'other')),
  account_id  text NOT NULL DEFAULT '',
  tax_kind    text NOT NULL DEFAULT '' CHECK (tax_kind ~ '^([a-z][a-z0-9_]{0,63})?$'),
  state       text NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'closed')),
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS income_source_person_idx ON finance.income_source (person);

CREATE TABLE IF NOT EXISTS finance.income_version (
  id            bigserial PRIMARY KEY,
  source_id     bigint NOT NULL REFERENCES finance.income_source (id) ON DELETE CASCADE,
  valid_from    date NOT NULL,
  currency      text NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
  pay_frequency text NOT NULL CHECK (pay_frequency IN ('monthly', 'biweekly', 'weekly')),
  anchor_date   date NOT NULL,
  gross_cents   bigint NOT NULL CHECK (gross_cents >= 0),
  net_cents     bigint NOT NULL CHECK (net_cents >= 0),
  deductions_cents bigint NOT NULL DEFAULT 0 CHECK (deductions_cents >= 0),
  withheld_cents bigint NOT NULL DEFAULT 0 CHECK (withheld_cents >= 0),
  confirmed_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_id, valid_from)
);

CREATE TABLE IF NOT EXISTS finance.income_component (
  id          bigserial PRIMARY KEY,
  version_id  bigint NOT NULL REFERENCES finance.income_version (id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('bonus', 'overtime', 'allowance', 'extra_month', 'other')),
  nature      text NOT NULL CHECK (nature IN ('fixed', 'variable')),
  month       smallint NOT NULL DEFAULT 0 CHECK (month BETWEEN 0 AND 12),
  cents       bigint NOT NULL CHECK (cents >= 0),
  low_cents   bigint NOT NULL CHECK (low_cents >= 0),
  high_cents  bigint NOT NULL CHECK (high_cents >= 0),
  p_bp        integer NOT NULL DEFAULT 10000 CHECK (p_bp BETWEEN 0 AND 10000)
);
CREATE INDEX IF NOT EXISTS income_component_version_idx ON finance.income_component (version_id);

-- the shares of a source between the people who split it (a pair, a household): basis points, summing to 10000 (checked by the writer); the owner holds the remainder
CREATE TABLE IF NOT EXISTS finance.income_share (
  source_id   bigint NOT NULL REFERENCES finance.income_source (id) ON DELETE CASCADE,
  person      text NOT NULL,
  share_bp    integer NOT NULL CHECK (share_bp BETWEEN 0 AND 10000),
  PRIMARY KEY (source_id, person)
);
