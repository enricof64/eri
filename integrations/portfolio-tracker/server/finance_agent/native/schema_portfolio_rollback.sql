-- Rollback of schema_portfolio.sql (SPEC 942, slice P3). Take a dump first: finance.activity holds the only non-derived facts.
-- Leaves the bank-side tables (schema.sql, schema_budget.sql, schema_raw.sql, schema_hist.sql) untouched.
DROP TABLE IF EXISTS finance.snapshot_day, finance.position_day, finance.disposal, finance.lot,
  finance.market_setting, finance.market_block, finance.market_call_status, finance.market_call,
  finance.price_coverage, finance.fx_rate, finance.price, finance.split_event, finance.activity,
  finance.portfolio_account, finance.instrument_unresolved, finance.instrument_alias, finance.instrument;
DELETE FROM finance.schema_version WHERE version = 942;
