-- 0042_user_assistant_name.sql
--
-- The name each person gives their assistant (ERI stays the name of the platform; the conversational agent may be called
-- anything the person chooses). brain_core/assistant_name.py validates it on every write and every read.
--
-- * ONE nullable column, no default, nothing backfilled: NULL means «follow the instance setting» (itself defaulting to
--   ERI), so every existing person keeps today's behaviour and old images that do not know the column are unaffected.
-- * The same column is created by eri-brain-api's registry bootstrap (brain_api/identity.py `_ensure_users_tables`).
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0042_user_assistant_name.sql.

ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS assistant_name text;
