-- Rollback of schema_derive.sql (SPEC §925 C8-a). Removes the link from native transactions to raw records; no transaction,
-- category, rule or link is deleted, and the raw ledger is untouched. Safe with the flag off.
DROP INDEX IF EXISTS finance.transaction_raw_id_idx;
ALTER TABLE finance.transaction DROP COLUMN IF EXISTS normaliser_version;
ALTER TABLE finance.transaction DROP COLUMN IF EXISTS raw_id;
DO $$ BEGIN
  IF to_regclass('finance.schema_version') IS NOT NULL THEN DELETE FROM finance.schema_version WHERE version = 9251; END IF;
END $$;
