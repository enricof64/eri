-- rollback/0020_distill_classification.sql — undo migrations/0020_distill_classification.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0020_distill_classification.sql
--
-- What is lost: the classifier's verdicts stored on the candidates. The candidates themselves, their status and the
-- memories already written stay. Turn the classifier off first (DISTILL_CLASSIFY=off) or the next completion fails.

DROP INDEX IF EXISTS distill_candidates_decision_idx;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS classified_at;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS classification;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS decision;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS doc_mode;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS doc_author;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS doc_subject;
ALTER TABLE distill_candidates DROP COLUMN IF EXISTS doc_type;
DELETE FROM schema_migrations WHERE version = '0020_distill_classification';
