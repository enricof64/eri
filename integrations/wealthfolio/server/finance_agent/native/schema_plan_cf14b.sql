-- ERI Finance cash flow, slice CF14b (docs/dev/eri-finance-cashflow.md 23): the assignment rules of a side activity («every movement of this merchant is a cost of the let property»).
-- Additive and idempotent. Rollback: schema_plan_cf14b_rollback.sql, which must run BEFORE schema_plan_cf14_rollback.sql (this table points at finance.side_activity).
-- A rule is the condition tree of the rule engine (plan/rules.py) stored as it was validated, a category key of the activity and a priority: no description or account number
-- beyond the ids the person's own conditions name. Nothing here creates, alters or drops finance.activity (the portfolio journal).

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.side_activity_rule (
  id           bigserial PRIMARY KEY,
  activity_id  bigint NOT NULL REFERENCES finance.side_activity (id) ON DELETE CASCADE,
  category_key text NOT NULL DEFAULT '',
  conditions   jsonb NOT NULL,
  priority     integer NOT NULL DEFAULT 100 CHECK (priority BETWEEN 1 AND 1000),
  created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS side_activity_rule_act_idx ON finance.side_activity_rule (activity_id);
