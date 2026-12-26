-- Rollback of schema_plan_income_review.sql: drops only the table that file added (decisions on large credits are forgotten; the credits wait for review again). Safe to run twice.
DROP TABLE IF EXISTS finance.credit_mark;
