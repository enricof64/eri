-- ERI Fiscale, caller side (docs/dev/eri-finance-cashflow.md 27.3), flag FINANCE_PLAN_CASHFLOW_TAX: what the person tells the tax module. Additive and idempotent,
-- applied by the tax store itself (PgTax.ensure_schema(), the first time a tax route is used, so only with FINANCE_PLAN_ENABLED and FINANCE_PLAN_CASHFLOW_TAX on); it is NOT in plan_schema_files(), so the other slices' schema is untouched. Person-scoped (every row has `person` and every query filters on it).
-- Generic fields only: a country, a household situation and count, kinds from a pack's own vocabulary, whole cents, dates, and OPAQUE references to a document or to
-- an expense. No name, address, employer or text of a document. The parameter packs are NOT stored here: they are shipped data; only the person's own overrides are.
-- A declared item counts only in state `confirmed`, and only a person moves it there (`confirmed_by` is set with it, the CHECK below keeps the two together).
-- Rollback: schema_plan_tax_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.tax_profile (
  person        text PRIMARY KEY,
  country       text NOT NULL CHECK (country ~ '^[A-Z]{2}$'),
  filing_mode   text NOT NULL DEFAULT 'individual' CHECK (filing_mode IN ('individual', 'joint')),
  situation     text NOT NULL DEFAULT 'single' CHECK (situation IN ('single', 'couple')),
  members       integer NOT NULL DEFAULT 1 CHECK (members BETWEEN 1 AND 20),
  region        text NOT NULL DEFAULT '',
  municipality  text NOT NULL DEFAULT '',
  zone          text NOT NULL DEFAULT '',
  updated_at    timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE finance.tax_profile ADD COLUMN IF NOT EXISTS partner text NOT NULL DEFAULT '';

CREATE TABLE IF NOT EXISTS finance.tax_income (
  person            text NOT NULL,
  id                text NOT NULL,
  tax_year          integer NOT NULL CHECK (tax_year BETWEEN 2000 AND 2100),
  kind              text NOT NULL,
  gross_cents       bigint NOT NULL CHECK (gross_cents >= 0),
  gross_low_cents   bigint CHECK (gross_low_cents >= 0),
  gross_high_cents  bigint CHECK (gross_high_cents >= 0),
  costs_cents       bigint NOT NULL DEFAULT 0 CHECK (costs_cents >= 0),
  withheld_cents    bigint NOT NULL DEFAULT 0 CHECK (withheld_cents >= 0),
  regime            text NOT NULL DEFAULT '',
  updated_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, id)
);
CREATE INDEX IF NOT EXISTS tax_income_person_year_idx ON finance.tax_income (person, tax_year);

CREATE TABLE IF NOT EXISTS finance.tax_payment (
  person    text NOT NULL,
  id        text NOT NULL,
  tax_year  integer NOT NULL CHECK (tax_year BETWEEN 2000 AND 2100),
  paid_on   date NOT NULL,
  kind      text NOT NULL CHECK (kind IN ('instalment', 'balance', 'refund')),
  cents     bigint NOT NULL CHECK (cents > 0),
  PRIMARY KEY (person, id)
);
CREATE INDEX IF NOT EXISTS tax_payment_person_year_idx ON finance.tax_payment (person, tax_year);

CREATE TABLE IF NOT EXISTS finance.tax_declared_item (
  person         text NOT NULL,
  id             text NOT NULL,
  tax_year       integer NOT NULL CHECK (tax_year BETWEEN 2000 AND 2100),
  kind           text NOT NULL,
  base_cents     bigint NOT NULL CHECK (base_cents > 0),
  paid_on        date NOT NULL,
  state          text NOT NULL DEFAULT 'proposed' CHECK (state IN ('proposed', 'confirmed', 'dismissed')),
  proposed_by    text NOT NULL DEFAULT 'person' CHECK (proposed_by IN ('person', 'agent')),
  rule_ref       text NOT NULL DEFAULT '',
  pack_version   integer,
  pack_as_of     text NOT NULL DEFAULT '',
  evidence_ref   text NOT NULL DEFAULT '',
  source_ref     text NOT NULL DEFAULT '',
  confirmed_by   text NOT NULL DEFAULT '',
  confirmed_on   date,
  updated_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, id),
  CHECK ((state = 'confirmed') = (confirmed_by <> ''))
);
CREATE INDEX IF NOT EXISTS tax_declared_item_person_year_idx ON finance.tax_declared_item (person, tax_year);

-- the override layer: one row per number the person changed in a rule of a pack (`rule_id`), or the rows of a custom flat-tax set (`rule_id = '*flat_tax'`).
CREATE TABLE IF NOT EXISTS finance.tax_override (
  person      text NOT NULL,
  country     text NOT NULL CHECK (country ~ '^[A-Z]{2}$'),
  tax_year    integer NOT NULL CHECK (tax_year BETWEEN 2000 AND 2100),
  rule_id     text NOT NULL,
  field       text NOT NULL,
  value       bigint NOT NULL CHECK (value >= 0),
  text_value  text NOT NULL DEFAULT '',
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, country, tax_year, rule_id, field)
);
