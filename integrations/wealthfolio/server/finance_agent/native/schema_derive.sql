-- ERI Finance, derived layer (SPEC §925 C8-a): `finance.transaction` as a COPY derived from the raw ledger.
-- Applied by `native/derive.py` only when FINANCE_DERIVE_ENABLED, FINANCE_RAW_ENABLED and FINANCE_NATIVE_ENABLED are on, after
-- schema.sql and schema_raw.sql. Additive and idempotent. The raw ledger is never touched by it: this file only gives the native
-- transaction a link back to the raw record it was copied from.
-- No foreign key to finance.raw_transaction on purpose: a purge of the raw ledger must never block, or silently delete, what the
-- person has since categorised, linked or split in the native store.
-- Rollback: schema_derive_rollback.sql (drops the link, not the transactions).

ALTER TABLE finance.transaction ADD COLUMN IF NOT EXISTS raw_id bigint;
ALTER TABLE finance.transaction ADD COLUMN IF NOT EXISTS normaliser_version smallint;
CREATE UNIQUE INDEX IF NOT EXISTS transaction_raw_id_idx ON finance.transaction (raw_id) WHERE raw_id IS NOT NULL;

INSERT INTO finance.schema_version (version) VALUES (9251) ON CONFLICT DO NOTHING;
