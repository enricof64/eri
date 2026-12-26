-- ERI Finance native mode (SPEC §904): the login role that OWNS the `finance` schema and nothing else.
-- Apply ONCE as a database administrator, against the database that will hold ERI's finance data (a dedicated database
-- is best; the Second Brain's Postgres works too):
--   docker exec -i <postgres> psql -U <admin> -d <database> -v pw="'<generated password>'" \
--     < integrations/portfolio-tracker/sql/finance-native-role.sql
-- then give finance-agent the DSN as a secret FILE (never in compose), FINANCE_NATIVE_PG_DSN_FILE:
--   postgresql://eri_finance:<password>@<postgres>:5432/<database>
-- finance-agent creates and updates the tables itself (finance_agent/native/schema.sql, idempotent) and refuses to run
-- if this role is a superuser. It has no access to any other schema or to the bank feed's `raw_transactions`
-- (that one is read through the separate SELECT-only role of readonly-role.sql).

CREATE ROLE eri_finance LOGIN PASSWORD :pw
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS
  CONNECTION LIMIT 5;
ALTER ROLE eri_finance SET statement_timeout = '30s';
ALTER ROLE eri_finance SET idle_in_transaction_session_timeout = '30s';

DO $$ BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO eri_finance', current_database());
  -- CREATE on the database is what `CREATE SCHEMA IF NOT EXISTS finance` needs, even when the schema exists
  EXECUTE format('GRANT CREATE ON DATABASE %I TO eri_finance', current_database());
END $$;
CREATE SCHEMA IF NOT EXISTS finance AUTHORIZATION eri_finance;

-- Check (expect: f | t | t — USAGE on `public` comes from PUBLIC; the role has no table privilege outside `finance`):
SELECT r.rolsuper,
       has_schema_privilege('eri_finance', 'finance', 'CREATE') AS owns_finance,
       has_schema_privilege('eri_finance', 'public', 'USAGE') AS reads_public
FROM pg_roles r WHERE r.rolname = 'eri_finance';
