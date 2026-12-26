-- Rollback of schema_plan_tax.sql: drops only what that file created (the person's tax profile, incomes, payments, declared items and overrides). The shipped packs are
-- files and are not touched. Safe to run twice.
DROP TABLE IF EXISTS finance.tax_override;
DROP INDEX IF EXISTS finance.tax_declared_item_person_year_idx;
DROP TABLE IF EXISTS finance.tax_declared_item;
DROP INDEX IF EXISTS finance.tax_payment_person_year_idx;
DROP TABLE IF EXISTS finance.tax_payment;
DROP INDEX IF EXISTS finance.tax_income_person_year_idx;
DROP TABLE IF EXISTS finance.tax_income;
DROP TABLE IF EXISTS finance.tax_profile;
