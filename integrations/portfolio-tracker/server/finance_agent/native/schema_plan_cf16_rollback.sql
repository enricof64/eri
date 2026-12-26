-- Rollback of schema_plan_cf16.sql: forgets the income sources, versions, components and shares (no transaction, account or other number is touched). Safe to run twice.
DROP TABLE IF EXISTS finance.income_share;
DROP TABLE IF EXISTS finance.income_component;
DROP TABLE IF EXISTS finance.income_version;
DROP TABLE IF EXISTS finance.income_source;
