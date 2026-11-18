-- rollback/0018_phone_sms.sql — undo migrations/0018_phone_sms.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0018_phone_sms.sql
--
-- What is lost: the server copy of the phone SMS. The phones keep their own messages and a re-sync
-- would rebuild the copy (when the app sync is on).

DROP TABLE IF EXISTS brain_phone_sms;
DELETE FROM schema_migrations WHERE version = '0018_phone_sms';
