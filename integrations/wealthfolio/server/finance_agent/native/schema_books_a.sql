-- ERI Finance books, slice A (docs/dev/eri-finance-settings.md): the ALLOCATION of an amount of a bank outflow to a securities purchase (a BUY of
-- the person's broker account). One outflow can fund several purchases (50,000 split across five securities), one purchase can be funded by
-- several outflows; the sum of the live allocations of an outflow never exceeds its amount and the sum of those of a purchase never exceeds its
-- cost plus the usual fees (both enforced by the store under advisory locks). Additive and idempotent (IF NOT EXISTS). No existing table is altered.
-- Rollback: schema_books_a_rollback.sql. Every row carries `person`; the description of a movement is never kept (the movement is named by the
-- 12-hex id the screens show). The amount is in the OUTFLOW's currency, which must be the purchase's.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.security_allocation (
  id               bigserial PRIMARY KEY,
  person           text NOT NULL,
  activity_id      text NOT NULL,                 -- the BUY as the person knows it (the first row of its correction chain)
  lot_activity_id  text NOT NULL DEFAULT '',      -- the effective activity (the origin of the lot it feeds) when the allocation was made
  broker_account   text NOT NULL,
  out_tx           text NOT NULL,                 -- the contract's movement id (sha1 prefix), not finance.transaction.id
  out_account      text NOT NULL,
  out_day          date,
  currency         char(3) NOT NULL DEFAULT 'EUR',
  amount_cents     bigint NOT NULL CHECK (amount_cents > 0),   -- the part of the outflow given to this purchase
  outflow_cents    bigint NOT NULL DEFAULT 0,                  -- |outflow| when it was allocated (a feed correction is detected against it)
  state            text NOT NULL CHECK (state IN ('confirmed', 'rejected', 'undone')),
  decided_by       text NOT NULL DEFAULT 'person' CHECK (decided_by = 'person'),   -- the agent may only PROPOSE: the person confirms
  created_at       timestamptz NOT NULL DEFAULT now(),
  decided_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, activity_id, out_tx)
);
CREATE INDEX IF NOT EXISTS security_allocation_person_idx ON finance.security_allocation (person, state);
CREATE INDEX IF NOT EXISTS security_allocation_out_idx ON finance.security_allocation (person, out_tx) WHERE state = 'confirmed';

INSERT INTO finance.schema_version (version) VALUES (970) ON CONFLICT DO NOTHING;
