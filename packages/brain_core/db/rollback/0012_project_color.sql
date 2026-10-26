-- rollback/0012_project_color.sql — undo migrations/0012_project_color.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0012_project_color.sql

ALTER TABLE brain_projects DROP COLUMN IF EXISTS color;
DELETE FROM schema_migrations WHERE version = '0012_project_color';
