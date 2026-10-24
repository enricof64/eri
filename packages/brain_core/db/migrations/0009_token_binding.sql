-- 0009_token_binding.sql
--
-- Second Brain Work, Phase 2 PR 6: an MCP token bound to a work space may also be
-- bound to ONE project of it and narrowed to some capabilities. SPEC §65; design
-- docs/design/work-phase2.md §8.2.
--
-- * Two NULLABLE columns on mcp_tokens (a metadata-only ALTER, like 0006 space_id):
--   NULL = no narrowing, so every existing token keeps its exact meaning and older
--   images (which select named columns) are unaffected.
-- * IDEMPOTENT (ADD COLUMN IF NOT EXISTS). REVERSIBLE: ../rollback/0009_token_binding.sql.

ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS project_id text;
ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS capabilities text[];
