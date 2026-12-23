-- 0037_token_idle.sql
--
-- The agent token model (docs/dev/mcp-token-model.md): an idle timeout and a "first use" stamp on MCP tokens.
--
-- * Two NULLABLE columns on mcp_tokens (a metadata-only ALTER, like 0006 and 0009): `idle_days` (the token stops working when it
--   has not been used for that many days; a never-used token counts from created_at) and `first_used_at` (stamped by the first
--   verify, which is what triggers the one "agent connected" notification).
-- * NOTHING EXISTING CHANGES MEANING. `idle_days` stays NULL for every row that exists (no idle expiry, so nobody is locked out by
--   this migration), and only tokens minted afterwards get the default (ERI_TOKEN_IDLE_DAYS, 90). The services' own tokens
--   (`internal-services`, `internal-services-ro`) are inserted without it and never idle.
-- * `first_used_at` is backfilled from `last_used_at` (else `created_at`) so that the tokens already in use do not all announce
--   themselves as "connected" the first time they are used after the upgrade.
-- * IDEMPOTENT (ADD COLUMN IF NOT EXISTS; the UPDATE only touches rows still NULL). REVERSIBLE: ../rollback/0037_token_idle.sql.
--   Older images select named columns, so they ignore the new ones.

ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS idle_days integer CHECK (idle_days IS NULL OR idle_days > 0);
ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS first_used_at timestamptz;

UPDATE mcp_tokens SET first_used_at = COALESCE(last_used_at, created_at) WHERE first_used_at IS NULL;
