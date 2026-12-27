-- rollback/0046_pim_review_audit.sql: undo migrations/0046_pim_review_audit.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0046_pim_review_audit.sql
--
-- What is lost: the audit rows of review actions (the reviewed notes keep their new sensitivity).

DROP TABLE IF EXISTS pim.review_audit;

DELETE FROM schema_migrations WHERE version = '0046_pim_review_audit';
