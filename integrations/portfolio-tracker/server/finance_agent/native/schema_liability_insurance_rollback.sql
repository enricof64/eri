-- Rollback of schema_liability_insurance.sql: forgets the insurance steps of every loan (terms, accounts and movements are not touched). Safe to run twice.
DROP TABLE IF EXISTS finance.liability_insurance;
