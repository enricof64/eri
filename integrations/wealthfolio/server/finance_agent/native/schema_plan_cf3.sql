-- ERI Finance cash flow, slice CF3 (docs/dev/eri-finance-cashflow.md 8, 14.2): the person's DECISIONS about expected occurrences of recurring
-- items. The occurrences themselves are derived at read time from the active recurring items (8.1: a cache, droppable and rebuilt to the same
-- rows), so only what the person decided is stored: a skipped occurrence, a bill marked as paid by hand, a payment confirmed, a suggested payment
-- refused. Keyed by the item's `sid` (the stable id every B4/CF2 write uses) and the due date. Person-scoped, ids and cents only: no description,
-- merchant text or account number. Additive and idempotent, applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED, after the B4 file.
-- Rollback: schema_plan_cf3_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.expected_occurrence (
  id            bigserial PRIMARY KEY,
  person        text NOT NULL,
  item_sid      text NOT NULL,
  due_date      date NOT NULL,
  decision      text NOT NULL CHECK (decision IN ('skipped', 'manual_paid', 'confirmed', 'rejected')),
  tx_id         text NOT NULL DEFAULT '',
  amount_cents  bigint,
  decided_on    date NOT NULL DEFAULT current_date,
  paid_on       date,
  decided_by    text NOT NULL DEFAULT 'person' CHECK (decided_by IN ('person', 'agent_card', 'engine')),
  created_at    timestamptz NOT NULL DEFAULT now(),
  CHECK ((decision IN ('confirmed', 'rejected')) = (tx_id <> '')),
  UNIQUE (person, item_sid, due_date, decision, tx_id)
);
-- one decision of the «state» kind per occurrence, and a movement confirms at most one occurrence
CREATE UNIQUE INDEX IF NOT EXISTS expected_occurrence_state_uq ON finance.expected_occurrence (person, item_sid, due_date)
  WHERE decision IN ('skipped', 'manual_paid', 'confirmed');
CREATE UNIQUE INDEX IF NOT EXISTS expected_occurrence_tx_uq ON finance.expected_occurrence (person, tx_id) WHERE decision = 'confirmed';
CREATE INDEX IF NOT EXISTS expected_occurrence_person_idx ON finance.expected_occurrence (person, due_date);
