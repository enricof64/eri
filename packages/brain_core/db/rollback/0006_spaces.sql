-- rollback/0006_spaces.sql — undo migrations/0006_spaces.sql. NOT run by migrate.py.
--
-- The runner only reads migrations/*.sql, so this file is never applied by
-- accident. Run it by hand, in one transaction, and ONLY if 0006 must really
-- leave the schema (rolling back the code never needs it: old images ignore
-- the new tables and columns):
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0006_spaces.sql
--
-- What is lost: every row of the new tables (spaces, memberships, projects,
-- links, project members, space audit), mcp_tokens.space_id,
-- brain_users.account_type and the `spaces.*` settings. In Phase 1 PR 1 that
-- is only what the backfill wrote (recomputed by re-applying 0006); from PR 2
-- on it is real data — take a dump of the mem0 database first, directly:
--   docker exec <postgres container> pg_dump -U mem0 mem0 | gzip > mem0-pre-rollback.sql.gz
-- (an install's backup-db.sh may not dump mem0 any more: check, do not assume).
--
-- brain_settings itself is NOT dropped: it predates 0006 (mem0-api creates it).
-- The schema_migrations row is removed last so that migrate.py re-applies 0006
-- cleanly afterwards.

-- Work spaces created through the API (Phase 1 PR 2 on) left registry rows:
-- the work scope (kind='work') and its agent scope. They are DEACTIVATED,
-- not deleted (their memories stay, like a deactivated person's), so an image
-- without spaces does not list them as users.
UPDATE brain_users SET active = false
 WHERE kind = 'work'
    OR owner_id IN (SELECT user_id FROM brain_users WHERE kind = 'work');

DROP TABLE IF EXISTS brain_project_members;
DROP TABLE IF EXISTS brain_project_links;
DROP TABLE IF EXISTS brain_projects;
DROP TABLE IF EXISTS brain_space_members;
DROP TABLE IF EXISTS brain_space_audit;
DROP TABLE IF EXISTS brain_spaces;

ALTER TABLE brain_users DROP CONSTRAINT IF EXISTS brain_users_account_type_chk;
ALTER TABLE brain_users DROP COLUMN IF EXISTS account_type;
ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS space_id;

DELETE FROM brain_settings WHERE key LIKE 'spaces.%';

DELETE FROM schema_migrations WHERE version = '0006_spaces';
