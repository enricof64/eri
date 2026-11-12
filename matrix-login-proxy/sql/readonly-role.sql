-- matrix-login-proxy: a login role that can only READ two tables of
-- mautrix-whatsapp's own database, never the bridge's full-access role.
-- Apply ONCE as the owner of mautrix_whatsapp (the role mautrix-whatsapp
-- itself connects as), e.g.:
--   docker exec -i matrix-postgres psql -U synapse -d mautrix_whatsapp \
--     -v pw="'<generated password>'" < matrix-login-proxy/sql/readonly-role.sql
-- then give matrix-login-proxy the DSN (secret file, never in compose):
--   postgresql://eri_matrix_login_ro:<password>@matrix-postgres:5432/mautrix_whatsapp
-- login_proxy/pgsource.py refuses to run a single real query if the role it
-- is connected as is superuser or may write user_portal/portal.

CREATE ROLE eri_matrix_login_ro LOGIN PASSWORD :pw
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 5;
ALTER ROLE eri_matrix_login_ro SET default_transaction_read_only = on;
ALTER ROLE eri_matrix_login_ro SET statement_timeout = '5s';
ALTER ROLE eri_matrix_login_ro SET idle_in_transaction_session_timeout = '15s';

-- the database this script is run against (psql -d mautrix_whatsapp)
DO $$ BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO eri_matrix_login_ro', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO eri_matrix_login_ro;
-- and nothing else: no message, no user_login, no media, no other table
GRANT SELECT ON TABLE public.user_portal TO eri_matrix_login_ro;
GRANT SELECT ON TABLE public.portal TO eri_matrix_login_ro;

-- Check (expect: f | t | t | f | f):
SELECT r.rolsuper,
       has_table_privilege('eri_matrix_login_ro', 'public.user_portal', 'SELECT') AS can_select_user_portal,
       has_table_privilege('eri_matrix_login_ro', 'public.portal', 'SELECT') AS can_select_portal,
       has_table_privilege('eri_matrix_login_ro', 'public.user_portal', 'INSERT') AS can_insert,
       has_table_privilege('eri_matrix_login_ro', 'public.message', 'SELECT') AS can_select_message
FROM pg_roles r WHERE r.rolname = 'eri_matrix_login_ro';
