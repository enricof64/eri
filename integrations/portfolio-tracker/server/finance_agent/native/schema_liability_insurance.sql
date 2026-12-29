-- ERI Finance: optional insurance on a loan, a short list of dated monthly steps (the amount in force from a date until the next step). Additive and idempotent;
-- applied by the assets store and the goals store. Rollback: schema_liability_insurance_rollback.sql. Nothing existing is altered: liability_terms keeps its columns, so a
-- server without this table simply has no insurance. Per person; account id, a date and an amount only.
CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.liability_insurance (
  account_id     text NOT NULL,
  person         text NOT NULL,
  effective_from date NOT NULL,
  monthly        numeric(16, 2) NOT NULL CHECK (monthly >= 0),
  PRIMARY KEY (account_id, effective_from)
);
CREATE INDEX IF NOT EXISTS liability_insurance_person_idx ON finance.liability_insurance (person);
