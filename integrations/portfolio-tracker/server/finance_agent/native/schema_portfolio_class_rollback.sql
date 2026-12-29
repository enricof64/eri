-- Rollback of schema_portfolio_class.sql (SPEC 942.7). Roll the code back first. Loses only the record of WHO chose each kind /
-- asset class: the kind and asset_class values themselves stay.
ALTER TABLE finance.instrument DROP CONSTRAINT IF EXISTS instrument_class_source_check;
ALTER TABLE finance.instrument DROP COLUMN IF EXISTS class_source;
