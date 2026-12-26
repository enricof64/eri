-- ERI Finance cash flow: the person's decision on a large credit that waits for review (income, loan, sale proceeds, own money).
-- Additive and idempotent, applied by the credit-mark store only with FINANCE_PLAN_ENABLED. Rollback: schema_plan_income_review_rollback.sql.
-- Rows hold an opaque movement id and a label only: no description, amount or counterparty.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.credit_mark (
  person    text NOT NULL,
  tx_id     text NOT NULL CHECK (tx_id ~ '^[0-9a-f]{12}$'),
  label     text NOT NULL CHECK (label IN ('income', 'loan', 'sale_proceeds', 'own_money')),
  marked_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, tx_id)
);
