-- Rollback of schema_plan_cf14.sql: forgets the activities, their categories, assignments and tax rules (no transaction, account or other number is touched). Safe to run twice.
DROP TABLE IF EXISTS finance.side_activity_tax_rule;
DROP TABLE IF EXISTS finance.side_activity_assign;
DROP TABLE IF EXISTS finance.side_activity_category;
DROP TABLE IF EXISTS finance.side_activity;
