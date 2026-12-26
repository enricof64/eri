-- ERI Finance native portfolio: the MANUAL MATCH of a sale to the purchase lots it relieves (docs/dev/eri-finance-settings.md 3.2.1).
-- A SELL relieves lots by the account's cost-basis method (FIFO by default). A match is a fact the person confirmed: «of this sale, N units
-- come from that purchase». It is an INPUT of the recompute, never derived (lots and disposals are rebuilt from scratch and their ids are not
-- stable, so a match names the sale and the purchase by the id the person first knew, the first row of their correction chain, plus the day the
-- lot opened). Partial by design: the units matched to one sale may be fewer than the sale (the method relieves the rest), and one purchase
-- may be relieved by several sales. Both caps are enforced by the store under advisory locks. Additive and idempotent (IF NOT EXISTS); no
-- existing table is altered. Applied by the OWNER role of schema `finance` after schema_portfolio.sql. Rollback: schema_portfolio_match_rollback.sql.
-- Holds no name and no description: only ids, a day, a number of units and a state.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.sale_lot_match (
  id             bigserial PRIMARY KEY,
  person         text NOT NULL,
  account_id     text NOT NULL,
  sell_root      text NOT NULL,                  -- the SELL as the person knows it (first row of its correction chain)
  lot_root       text NOT NULL,                  -- the purchase that opened the lot, likewise
  lot_opened_on  date NOT NULL,                  -- tells apart the pieces of a purchase that a transfer carried in several lots
  units          numeric(28, 8) NOT NULL CHECK (units > 0),   -- units on the day of the sale (after any split before it)
  sale_day       date NOT NULL,
  state          text NOT NULL CHECK (state IN ('confirmed', 'undone')),
  decided_by     text NOT NULL DEFAULT 'person' CHECK (decided_by = 'person'),   -- the agent may only PROPOSE: the person confirms
  created_at     timestamptz NOT NULL DEFAULT now(),
  decided_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, sell_root, lot_root, lot_opened_on)
);
CREATE INDEX IF NOT EXISTS sale_lot_match_account_idx ON finance.sale_lot_match (person, account_id) WHERE state = 'confirmed';
CREATE INDEX IF NOT EXISTS sale_lot_match_lot_idx ON finance.sale_lot_match (person, lot_root, lot_opened_on) WHERE state = 'confirmed';

INSERT INTO finance.schema_version (version) VALUES (973) ON CONFLICT DO NOTHING;
