-- ERI Finance raw ledger (SPEC §925, phase R2): the append-only, provider-neutral copy of every transaction.
-- Applied ONLY when FINANCE_NATIVE_ENABLED and FINANCE_RAW_ENABLED are both on (PgRawStore.ensure_schema), by the same
-- OWNER role as schema.sql. Idempotent: every statement is IF NOT EXISTS / OR REPLACE, safe to run at every start.
-- Rollback: schema_raw_rollback.sql (drops everything below; the ledger itself is gone with it, take the dump first).
-- Always schema-qualified: the operator's bank feed table `raw_transactions` (txsource.py) is another thing.

CREATE SCHEMA IF NOT EXISTS finance;

CREATE TABLE IF NOT EXISTS finance.schema_version (
  version    integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

-- one row per person: the per-person data key (wrapped by the host key file) and the salt of `account_ref`.
-- The salt lives here, NOT in the key file, so losing the key file makes the payloads unreadable but never changes an
-- `account_ref`: the dedup keeps working without the key.
CREATE TABLE IF NOT EXISTS finance.raw_key (
  person       text PRIMARY KEY,
  key_id       text NOT NULL,
  wrapped_key  bytea NOT NULL,
  account_salt bytea NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now()
);

-- a batch is the only table of the ledger that is updated (counts, state): it is bookkeeping, not data
CREATE TABLE IF NOT EXISTS finance.raw_batch (
  id            bigserial PRIMARY KEY,
  person        text NOT NULL,
  provider      text NOT NULL,
  kind          text NOT NULL CHECK (kind IN ('sync', 'backfill', 'file', 'rawdb_import', 'migration', 'preview')),
  connection_id text,
  started_at    timestamptz NOT NULL DEFAULT now(),
  finished_at   timestamptz,
  window_from   date,
  window_to     date,
  cursor        jsonb NOT NULL DEFAULT '{}',
  fetched       integer NOT NULL DEFAULT 0,
  matched       integer NOT NULL DEFAULT 0,
  inserted      integer NOT NULL DEFAULT 0,
  doubtful      integer NOT NULL DEFAULT 0,
  state         text NOT NULL DEFAULT 'running' CHECK (state IN ('running', 'done', 'failed')),
  error_class   text NOT NULL DEFAULT '',
  file_sha256   text
);
CREATE INDEX IF NOT EXISTS raw_batch_person_idx ON finance.raw_batch (person, provider, finished_at);

-- the record: one per real transaction, the neutral projection of its FIRST sighting
CREATE TABLE IF NOT EXISTS finance.raw_transaction (
  id             bigserial PRIMARY KEY,
  person         text NOT NULL,
  account_ref    text NOT NULL,
  booked_at      date NOT NULL,
  value_at       date,
  amount         numeric(16, 2) NOT NULL,           -- signed, outflows negative
  currency       char(3) NOT NULL,
  description    text NOT NULL DEFAULT '',
  counterparty   text NOT NULL DEFAULT '',
  fp             text NOT NULL,
  fp_version     smallint NOT NULL,
  occurrence     integer NOT NULL CHECK (occurrence >= 1),
  first_batch_id bigint NOT NULL REFERENCES finance.raw_batch (id),
  created_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, account_ref, fp, occurrence)
);
CREATE INDEX IF NOT EXISTS raw_transaction_day_idx ON finance.raw_transaction (person, account_ref, booked_at);
CREATE INDEX IF NOT EXISTS raw_transaction_fp_idx ON finance.raw_transaction (person, account_ref, fp);

-- a sighting: the same movement seen by a feed, a second provider, a file. Many per record.
CREATE TABLE IF NOT EXISTS finance.raw_source (
  id                   bigserial PRIMARY KEY,
  raw_id               bigint NOT NULL REFERENCES finance.raw_transaction (id),
  person               text NOT NULL,
  account_ref          text NOT NULL,
  batch_id             bigint NOT NULL REFERENCES finance.raw_batch (id),
  provider             text NOT NULL,
  institution          text NOT NULL DEFAULT '',
  connection_id        text,
  provider_account_uid text NOT NULL DEFAULT '',
  provider_txn_id      text NOT NULL,
  id_kind              text NOT NULL CHECK (id_kind IN ('provider', 'derived')),
  status               text NOT NULL CHECK (status IN ('pending', 'booked')),
  payload              bytea,                       -- the original provider object, AES-256-GCM; NULL = reconstructed or purged
  payload_sha256       text NOT NULL,               -- hash of the canonical PLAINTEXT json (never of the ciphertext)
  payload_redacted     text[] NOT NULL DEFAULT '{}',
  source_meta          jsonb NOT NULL DEFAULT '{}',
  adapter_version      text NOT NULL DEFAULT '',
  seen_at              timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, provider, account_ref, provider_txn_id, status, payload_sha256)
);
CREATE INDEX IF NOT EXISTS raw_source_raw_idx ON finance.raw_source (raw_id);
CREATE INDEX IF NOT EXISTS raw_source_batch_idx ON finance.raw_source (batch_id);

-- extra fingerprint versions of a record (a canonicalisation change adds rows, never edits)
CREATE TABLE IF NOT EXISTS finance.raw_fingerprint (
  raw_id     bigint NOT NULL REFERENCES finance.raw_transaction (id),
  fp_version smallint NOT NULL,
  fp         text NOT NULL,
  PRIMARY KEY (raw_id, fp_version)
);

-- a doubtful pair, decided once by the person and never asked again
CREATE TABLE IF NOT EXISTS finance.raw_match_decision (
  id           bigserial PRIMARY KEY,
  person       text NOT NULL,
  account_ref  text NOT NULL,
  incoming_key text NOT NULL,
  raw_id       bigint NOT NULL REFERENCES finance.raw_transaction (id),
  decision     text NOT NULL CHECK (decision IN ('same', 'different')),
  decided_by   text NOT NULL,
  decided_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (person, incoming_key, raw_id)
);

-- the person's own confirmation that a provider's account is an account they already have
CREATE TABLE IF NOT EXISTS finance.account_ref_map (
  person               text NOT NULL,
  provider             text NOT NULL,
  provider_account_uid text NOT NULL,
  account_ref          text NOT NULL,
  confirmed_by         text NOT NULL,
  confirmed_at         timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (person, provider, provider_account_uid)
);

-- the state of a record is DERIVED from its sightings, never stored (`vanished` needs the feed's history and is
-- computed by the application: dedup.record_state)
CREATE OR REPLACE VIEW finance.raw_record_state AS
SELECT t.id AS raw_id, t.person, t.account_ref,
       CASE WHEN bool_or(s.status = 'booked') THEN 'booked' ELSE 'pending' END AS state,
       count(*) AS sightings
FROM finance.raw_transaction t JOIN finance.raw_source s ON s.raw_id = t.id
GROUP BY t.id, t.person, t.account_ref;

-- append-only AT THE DATABASE. UPDATE is refused everywhere except the payload purge (payload -> NULL and nothing else,
-- with the switch on); DELETE and TRUNCATE are refused unless the transaction switched `finance.raw_purge` on
-- (only the purge job does, SPEC §925, phase C8). The switch is SET LOCAL: it ends with the transaction.
-- This guards against bugs and mistakes in the application; the schema owner can always drop a trigger.
CREATE OR REPLACE FUNCTION finance.raw_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE purge boolean := coalesce(current_setting('finance.raw_purge', true), '') = 'on';
BEGIN
  IF TG_OP = 'UPDATE' THEN
    -- nested on purpose: plpgsql does not short-circuit, and only raw_source has a `payload` field
    IF purge AND TG_TABLE_NAME = 'raw_source' THEN
      IF OLD.payload IS NOT NULL AND NEW.payload IS NULL AND (to_jsonb(NEW) - 'payload') = (to_jsonb(OLD) - 'payload') THEN
        RETURN NEW;
      END IF;
    END IF;
    RAISE EXCEPTION 'finance.% is append-only: UPDATE refused', TG_TABLE_NAME USING ERRCODE = 'restrict_violation';
  END IF;
  IF purge THEN
    IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
    RETURN NULL;
  END IF;
  RAISE EXCEPTION 'finance.% is append-only: % needs the purge switch', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'restrict_violation';
END $$;

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['raw_key', 'raw_transaction', 'raw_source', 'raw_fingerprint', 'raw_match_decision'] LOOP
    EXECUTE format('DROP TRIGGER IF EXISTS %I ON finance.%I', t || '_append_only', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE UPDATE OR DELETE ON finance.%I FOR EACH ROW EXECUTE FUNCTION finance.raw_guard()',
                   t || '_append_only', t);
    EXECUTE format('DROP TRIGGER IF EXISTS %I ON finance.%I', t || '_no_truncate', t);
    EXECUTE format('CREATE TRIGGER %I BEFORE TRUNCATE ON finance.%I FOR EACH STATEMENT EXECUTE FUNCTION finance.raw_guard()',
                   t || '_no_truncate', t);
  END LOOP;
END $$;

INSERT INTO finance.schema_version (version) VALUES (2) ON CONFLICT DO NOTHING;
