-- rollback/0045_people_summary.sql — undo migrations/0045_people_summary.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0045_people_summary.sql
--
-- What is lost: the summaries (the generated ones are rebuilt on the next run; the ones the owner wrote or pinned are not).

DROP TABLE IF EXISTS people_summary;

DELETE FROM schema_migrations WHERE version = '0045_people_summary';
