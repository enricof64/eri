-- Rollback of schema_plan_cf13.sql: forgets the saved debt-payoff plan (the debts themselves, their minimums and every other number are untouched). Safe to run twice.
DROP TABLE IF EXISTS finance.debt_plan;
