-- ERI Finance balance anchors: a balance the person typed (or read from their previous tool) at a date, so an account the bank feed
-- gives no balance for can show «anchor + the booked movements after it». Applied by AnchorStore.ensure_schema() with the OWNER role of
-- schema `finance`, idempotent. Rollback: schema_anchor_rollback.sql. One row per account; it never replaces `account.balance`.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.balance_anchor (
  account_id text PRIMARY KEY REFERENCES finance.account (id) ON DELETE CASCADE,
  amount     numeric(16, 2) NOT NULL,
  as_of      date NOT NULL,                                    -- the balance at the END of this day
  source     text NOT NULL CHECK (source IN ('typed', 'wealthfolio')),
  note       text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);
