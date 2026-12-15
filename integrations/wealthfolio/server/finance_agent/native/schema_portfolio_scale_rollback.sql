-- Rollback of schema_portfolio_scale.sql (SPEC 942.5). Roll the code back first. Loses only the per-instrument unit of the latest
-- quote source: instruments go back to «as quoted» (1); stored prices are untouched.
ALTER TABLE finance.instrument DROP CONSTRAINT IF EXISTS instrument_quote_scale_positive;
ALTER TABLE finance.instrument DROP COLUMN IF EXISTS quote_scale;
