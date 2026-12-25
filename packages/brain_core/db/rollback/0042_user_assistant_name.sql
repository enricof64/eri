-- rollback/0042_user_assistant_name.sql — undo migrations/0042_user_assistant_name.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0042_user_assistant_name.sql
--
-- What is lost: the names people chose for their assistant (they fall back to the instance setting, then to ERI).

ALTER TABLE brain_users DROP COLUMN IF EXISTS assistant_name;

DELETE FROM schema_migrations WHERE version = '0042_user_assistant_name';
