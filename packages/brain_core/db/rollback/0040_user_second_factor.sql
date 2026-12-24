-- rollback/0040_user_second_factor.sql — undo migrations/0040_user_second_factor.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0040_user_second_factor.sql
--
-- What is lost: every enrolment (sealed secrets and recovery-code hashes). People enrol again. The policy row in
-- brain_settings (`auth_2fa`) is removed too, so after a rollback nothing demands a factor that no longer exists.

DROP TABLE IF EXISTS user_second_factor;
DELETE FROM brain_settings WHERE key = 'auth_2fa';

DELETE FROM schema_migrations WHERE version = '0040_user_second_factor';
