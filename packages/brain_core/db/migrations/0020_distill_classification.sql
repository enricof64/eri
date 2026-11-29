-- 0020_distill_classification.sql
--
-- The document classifier (SPEC: memories from documents) runs BEFORE the extraction and leaves its verdict on the
-- candidate: what the document is, whom it is about, who wrote it, in which mode, and what the distiller was allowed to
-- do with it (extract / propose / skip). `classification` keeps the whole verdict with its statistics (no document text).
--
-- ADDITIVE columns only, nothing is backfilled (existing rows keep NULL = "not classified"), older images ignore them.
-- IDEMPOTENT. REVERSIBLE: ../rollback/0020_distill_classification.sql. Not applied automatically: run migrate.py (see README).
-- The classifier itself is on/shadow/off via DISTILL_CLASSIFY in mem0-ingest.

ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS doc_type text;
ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS doc_subject text;
ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS doc_author text;
ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS doc_mode text;
ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS decision text;
ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS classification jsonb;
ALTER TABLE distill_candidates ADD COLUMN IF NOT EXISTS classified_at timestamptz;

CREATE INDEX IF NOT EXISTS distill_candidates_decision_idx ON distill_candidates (decision) WHERE decision IS NOT NULL;
