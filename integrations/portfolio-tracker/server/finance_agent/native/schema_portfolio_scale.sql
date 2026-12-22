-- ERI Finance native portfolio: the unit of an instrument's LATEST-quote source (SPEC 942.5, price sync «latest» step).
-- A percent-quoted bond held as EUR nominal is valued with 0.01 (86.125 % -> 0.86125 per unit); a fund or an ETF keeps 1 (as quoted).
-- Applied right after schema_portfolio.sql by the same OWNER role, only when FINANCE_NATIVE_ENABLED and FINANCE_PORTFOLIO_ENABLED are on.
-- Idempotent (IF NOT EXISTS), additive (every existing row gets 1 = no change), holds a ratio only: no amount, no name.
-- Rollback: schema_portfolio_scale_rollback.sql (roll the CODE back first: it reads and writes this column).
ALTER TABLE finance.instrument ADD COLUMN IF NOT EXISTS quote_scale numeric(20, 8) NOT NULL DEFAULT 1;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'instrument_quote_scale_positive') THEN
    ALTER TABLE finance.instrument ADD CONSTRAINT instrument_quote_scale_positive CHECK (quote_scale > 0);
  END IF;
END
$$;
