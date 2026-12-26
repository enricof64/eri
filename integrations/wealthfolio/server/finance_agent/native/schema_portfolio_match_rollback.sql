-- Rollback of schema_portfolio_match.sql (docs/dev/eri-finance-settings.md 3.2.1). Undo the matches from the app first if you want the audit
-- of what was matched: dropping the table forgets them, and the next recompute relieves every sale by the account's method again.
DROP TABLE IF EXISTS finance.sale_lot_match;
DELETE FROM finance.schema_version WHERE version = 973;
