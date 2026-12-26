-- ERI Finance sync scheduler (G4): what the scheduled run did to each bank connection, which consent alarms were already
-- sent, and a heartbeat per pass. Codes, counts and dates only: never an amount, a description, a payload or a bank error text.
-- Applied by `syncjob.PgSyncStatus.ensure_schema` (idempotent), by the same role as schema.sql.
-- Rollback: schema_syncjob_rollback.sql.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.sync_status (
  connection_id    text PRIMARY KEY,
  person           text NOT NULL,
  provider         text NOT NULL DEFAULT '',
  last_run_at      timestamptz,
  last_success_at  timestamptz,
  last_result      text NOT NULL DEFAULT '',
  last_error_class text NOT NULL DEFAULT '',
  failure_streak   integer NOT NULL DEFAULT 0 CHECK (failure_streak >= 0),
  next_run_at      timestamptz,
  updated_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS sync_status_person_idx ON finance.sync_status (person);

-- one row per alarm already delivered: the token carries the threshold and the consent end (or the streak start), so a renewed consent re-arms
CREATE TABLE IF NOT EXISTS finance.sync_alarm (
  connection_id text NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('consent', 'expired', 'streak')),
  token         text NOT NULL,
  sent_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (connection_id, kind, token)
);

-- single row: the last pass of the scheduler (the health check reads it)
CREATE TABLE IF NOT EXISTS finance.sync_pass (
  id          integer PRIMARY KEY CHECK (id = 1),
  started_at  timestamptz,
  finished_at timestamptz,
  persons     integer NOT NULL DEFAULT 0,
  connections integer NOT NULL DEFAULT 0,
  failed      integer NOT NULL DEFAULT 0
);
