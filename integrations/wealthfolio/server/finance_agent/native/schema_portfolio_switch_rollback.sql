-- Rollback of schema_portfolio_switch.sql (SPEC 942.11, slice P6). The audit trail goes with it: dump it first if it matters.
-- Switching back to the wrapper does NOT need this: set the source back (a flip of one row), nothing here has to be dropped.
DROP TABLE IF EXISTS finance.portfolio_audit;
DROP TABLE IF EXISTS finance.portfolio_setting;
