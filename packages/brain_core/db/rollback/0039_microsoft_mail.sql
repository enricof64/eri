-- rollback/0039_microsoft_mail.sql — undo migrations/0039_microsoft_mail.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0039_microsoft_mail.sql
--
-- What is lost: every linked Microsoft account (sealed tokens) and the sign-ins in progress. People link again.
-- Nothing at Microsoft changes: the grants stay until the person removes ERI in their Microsoft account.

DROP TABLE IF EXISTS brain_microsoft_oauth_states;
DROP TABLE IF EXISTS brain_microsoft_accounts;

DELETE FROM schema_migrations WHERE version = '0039_microsoft_mail';
