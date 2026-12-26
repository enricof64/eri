-- ERI Finance read audit (G5): who read what, when, with which parameter NAMES. Never a parameter value, a search term,
-- an amount, a path value (the route TEMPLATE is stored) or a response body. Applied by `readaudit.PgReadAudit.ensure_schema` (idempotent).
-- Retention: `readaudit.purge` (FINANCE_READ_AUDIT_RETENTION_DAYS, default 365). Rollback: schema_readaudit_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.read_audit (
  id          bigserial PRIMARY KEY,
  person      text NOT NULL,
  at          timestamptz NOT NULL DEFAULT now(),
  method      text NOT NULL DEFAULT 'GET',
  route       text NOT NULL,
  params      text[] NOT NULL DEFAULT '{}',
  unknown     integer NOT NULL DEFAULT 0,
  status      smallint NOT NULL,
  rows_bucket text NOT NULL DEFAULT '0',
  duration_ms integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS read_audit_person_idx ON finance.read_audit (person, id DESC);
CREATE INDEX IF NOT EXISTS read_audit_at_idx ON finance.read_audit (at);
