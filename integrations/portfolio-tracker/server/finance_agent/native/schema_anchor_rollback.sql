-- Rollback of schema_anchor.sql: drops the typed anchors only (account balances and movements are not touched).
DROP TABLE IF EXISTS finance.balance_anchor;
