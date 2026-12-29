-- Rollback of schema_assets.sql (SPEC 922.2). Assets, valuations, links and rules go with it: take a dump first if they must be kept.
-- Transactions and accounts are never touched by the assets layer, so dropping it restores today's numbers exactly.
DROP TABLE IF EXISTS finance.provider_health;
DROP TABLE IF EXISTS finance.valuation_audit;
DROP TABLE IF EXISTS finance.valuation_setting;
DROP TABLE IF EXISTS finance.asset_line;
DROP TABLE IF EXISTS finance.asset_rule;
DROP TABLE IF EXISTS finance.asset_link;
DROP TABLE IF EXISTS finance.liability_terms;
DROP TABLE IF EXISTS finance.asset_valuation;
DROP TABLE IF EXISTS finance.asset_owner;
DROP TABLE IF EXISTS finance.asset;
DELETE FROM finance.schema_version WHERE version = 922;
