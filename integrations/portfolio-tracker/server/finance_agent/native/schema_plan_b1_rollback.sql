-- Rollback of schema_plan_b1.sql (SPEC 943.4). Links, rules and settings go with it: take a dump first if they must be kept.
-- Transactions are never touched by the plan layer, so dropping the overlay restores today's numbers exactly.
DROP TABLE IF EXISTS finance.transfer_rule;
DROP TABLE IF EXISTS finance.transfer_link;
DROP TABLE IF EXISTS finance.external_own_account;
ALTER TABLE finance.account DROP CONSTRAINT IF EXISTS account_liquidity_role_check;
ALTER TABLE finance.account DROP COLUMN IF EXISTS liquidity_role;
ALTER TABLE finance.account DROP COLUMN IF EXISTS is_card;
DROP TABLE IF EXISTS finance.plan_setting;
DELETE FROM finance.schema_version WHERE version = 943;
