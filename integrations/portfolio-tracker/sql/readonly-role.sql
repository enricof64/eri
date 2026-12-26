-- ERI Finance: a login role that can only READ the bank feed.
-- Apply ONCE as the owner of the database that holds the bank feed, e.g.:
--   docker exec -i <bankfeed-postgres> psql -U <owner> -d <bankfeed_db> \
--     -v pw="'<generated password>'" < integrations/portfolio-tracker/sql/readonly-role.sql
-- then give finance-agent the DSN (secret file, never in compose):
--   postgresql://eri_finance_ro:<password>@<bankfeed-postgres>:5432/<bankfeed_db>
-- finance-agent refuses to run if its role is superuser or may write the table.

CREATE ROLE eri_finance_ro LOGIN PASSWORD :pw
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 5;
ALTER ROLE eri_finance_ro SET default_transaction_read_only = on;
ALTER ROLE eri_finance_ro SET statement_timeout = '15s';
ALTER ROLE eri_finance_ro SET idle_in_transaction_session_timeout = '30s';

-- the database this script is run against (psql -d), whatever its name
DO $$ BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO eri_finance_ro', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO eri_finance_ro;
GRANT SELECT ON TABLE public.raw_transactions TO eri_finance_ro;   -- and nothing else (no other table)

-- Check (expect: f | t | f):
SELECT r.rolsuper,
       has_table_privilege('eri_finance_ro', 'public.raw_transactions', 'SELECT') AS can_select,
       has_table_privilege('eri_finance_ro', 'public.raw_transactions', 'INSERT') AS can_insert
FROM pg_roles r WHERE r.rolname = 'eri_finance_ro';
