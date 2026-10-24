-- rollback/0009_token_binding.sql — undo migrations/0009_token_binding.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0009_token_binding.sql
--
-- What is lost: the project binding and the capabilities of space tokens. Those
-- tokens would then reach their WHOLE space with their person's full role: revoke
-- them first unless that is intended:
--   DELETE FROM mcp_tokens WHERE project_id IS NOT NULL OR capabilities IS NOT NULL;

ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS capabilities;
ALTER TABLE mcp_tokens DROP COLUMN IF EXISTS project_id;

DELETE FROM schema_migrations WHERE version = '0009_token_binding';
