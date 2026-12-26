-- ERI Finance cash flow, slice CF1b (docs/dev/eri-finance-cashflow.md 24.5, 24.5a): an account may carry SEVERAL roles. The CF0 table had
-- UNIQUE (person, account_id); it becomes UNIQUE (person, account_id, role), one row per tag, each row keeping its own pool and activity.
-- Idempotent and applied by PgStore.ensure_schema() only with FINANCE_PLAN_ENABLED, after schema_plan_cf0.sql. The only thing it removes is the
-- NARROWER unique constraint (found by its columns, not by its generated name); no row is touched. Rollback: schema_plan_cf1b_rollback.sql.

DO $$
DECLARE c text;
BEGIN
  FOR c IN
    SELECT con.conname FROM pg_constraint con
     WHERE con.conrelid = 'finance.account_role'::regclass AND con.contype = 'u'
       AND (SELECT array_agg(att.attname::text ORDER BY att.attname::text) FROM pg_attribute att
             WHERE att.attrelid = con.conrelid AND att.attnum = ANY (con.conkey)) = ARRAY['account_id', 'person']
  LOOP
    EXECUTE format('ALTER TABLE finance.account_role DROP CONSTRAINT %I', c);
  END LOOP;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'finance.account_role'::regclass AND conname = 'account_role_person_account_role_key') THEN
    ALTER TABLE finance.account_role ADD CONSTRAINT account_role_person_account_role_key UNIQUE (person, account_id, role);
  END IF;
END $$;
