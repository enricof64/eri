-- ERI Finance books, slice A (docs/dev/eri-finance-settings.md): the link between a securities purchase (a BUY of the person's broker
-- account) and the bank outflow that paid it. Additive and idempotent (IF NOT EXISTS), applied by the books store at first use.
-- No existing table is altered. Rollback: schema_books_a_rollback.sql (drops only this slice's table; no fact is ever stored here).
-- Every row carries `person`; the description of a movement is never kept (the movement is named by the 12-hex id the screens show).

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS finance.security_link (
  id                  bigserial PRIMARY KEY,
  person              text NOT NULL,
  activity_id         text NOT NULL,                 -- the BUY as the person knows it (the first row of its correction chain)
  broker_account      text NOT NULL,
  out_tx              text NOT NULL,                 -- the contract's movement id (sha1 prefix), not finance.transaction.id
  out_account         text NOT NULL,
  out_day             date,
  amount_cents        bigint NOT NULL DEFAULT 0,     -- |outflow|
  gross_cents         bigint NOT NULL DEFAULT 0,     -- quantity x unit price
  fee_before_cents    bigint NOT NULL DEFAULT 0,
  fee_after_cents     bigint NOT NULL DEFAULT 0,
  transfer_link_id    bigint,                        -- the one-sided finance.transfer_link (kind 'investment') that keeps the outflow out of spend
  state               text NOT NULL CHECK (state IN ('confirmed', 'rejected', 'undone')),
  decided_by          text NOT NULL DEFAULT 'person' CHECK (decided_by IN ('person', 'agent_card')),
  created_at          timestamptz NOT NULL DEFAULT now(),
  decided_at          timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, activity_id, out_tx)
);
CREATE INDEX IF NOT EXISTS security_link_person_idx ON finance.security_link (person, state);
CREATE UNIQUE INDEX IF NOT EXISTS security_link_out_live ON finance.security_link (person, out_tx) WHERE state = 'confirmed';
CREATE UNIQUE INDEX IF NOT EXISTS security_link_act_live ON finance.security_link (person, activity_id) WHERE state = 'confirmed';

INSERT INTO finance.schema_version (version) VALUES (970) ON CONFLICT DO NOTHING;
