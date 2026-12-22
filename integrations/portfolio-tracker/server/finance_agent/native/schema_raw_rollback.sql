-- Rollback of schema_raw.sql (SPEC §925, phase R2). DESTRUCTIVE: it removes the raw ledger with everything in it
-- (records, sightings, payloads, decisions, the wrapped data keys). With FINANCE_RAW_ENABLED off nothing reads these
-- tables and the rest of the finance schema is untouched, so the normal rollback is just to turn the flag off.
-- Run it only after a dump, as the owner role. DROP is not blocked by the append-only triggers.

DROP VIEW IF EXISTS finance.raw_record_state;
DROP TABLE IF EXISTS finance.account_ref_map;
DROP TABLE IF EXISTS finance.raw_match_decision;
DROP TABLE IF EXISTS finance.raw_fingerprint;
DROP TABLE IF EXISTS finance.raw_source;
DROP TABLE IF EXISTS finance.raw_transaction;
DROP TABLE IF EXISTS finance.raw_batch;
DROP TABLE IF EXISTS finance.raw_key;
DROP FUNCTION IF EXISTS finance.raw_guard();
DO $$ BEGIN
  IF to_regclass('finance.schema_version') IS NOT NULL THEN DELETE FROM finance.schema_version WHERE version = 2; END IF;
END $$;
