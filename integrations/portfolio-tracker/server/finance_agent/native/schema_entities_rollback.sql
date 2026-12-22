-- Rollback of schema_entities.sql (SPEC 926.2). Stakes (equity_stake assets with their values and links) go with it: take a dump first if they must be kept.
-- No transaction and no account is touched; the 922 assets of every other category stay as they were.
DROP TABLE IF EXISTS finance.entity_holding;
DROP TABLE IF EXISTS finance.stake_flow;
DROP TABLE IF EXISTS finance.shareholder_loan;
DROP TABLE IF EXISTS finance.stake;
DELETE FROM finance.asset WHERE category = 'equity_stake';
ALTER TABLE finance.asset DROP CONSTRAINT IF EXISTS asset_category_check;
ALTER TABLE finance.asset ADD CONSTRAINT asset_category_check
  CHECK (category IN ('real_estate', 'vehicle', 'watch', 'precious_metal', 'art', 'collection', 'jewellery', 'business', 'other'));
DROP TABLE IF EXISTS finance.shareholder;
DROP TABLE IF EXISTS finance.entity_member;
DROP TABLE IF EXISTS finance.entity;
DELETE FROM finance.schema_version WHERE version = 926;
