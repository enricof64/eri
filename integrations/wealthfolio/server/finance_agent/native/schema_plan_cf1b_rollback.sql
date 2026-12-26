-- Rollback of schema_plan_cf1b.sql: back to ONE role per account. An account with several tags keeps its FIRST one (the lowest id, i.e. the tag
-- the person set first) and the others are removed, so the narrower unique constraint can come back; the stored `liquidity_role` was never
-- written by this layer, so removing a tag restores today's numbers exactly. Safe to run twice.
DELETE FROM finance.account_role a USING finance.account_role b WHERE a.person = b.person AND a.account_id = b.account_id AND a.id > b.id;
ALTER TABLE finance.account_role DROP CONSTRAINT IF EXISTS account_role_person_account_role_key;
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'finance.account_role'::regclass AND conname = 'account_role_person_account_id_key') THEN
    ALTER TABLE finance.account_role ADD CONSTRAINT account_role_person_account_id_key UNIQUE (person, account_id);
  END IF;
END $$;
