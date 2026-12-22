-- Rollback of schema_shares.sql: drops ONLY the shared-ownership tables (no other table is touched).
DROP TABLE IF EXISTS finance.shared_audit;
DROP TABLE IF EXISTS finance.shared_flow;
DROP TABLE IF EXISTS finance.shared_rule;
DROP TABLE IF EXISTS finance.shared_share;
DROP TABLE IF EXISTS finance.shared_value_proposal;
DROP TABLE IF EXISTS finance.shared_item_value;
DROP TABLE IF EXISTS finance.shared_item;
DELETE FROM finance.schema_version WHERE version = 960;
