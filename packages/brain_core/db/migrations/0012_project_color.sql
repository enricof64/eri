-- 0012_project_color.sql
--
-- Optional color (#rrggbb) for projects (SPEC §51).
--
-- * One NULLABLE column: NULL = no colour assigned, so every existing row keeps
--   its current meaning. Older images select named columns and never see this
--   column; on such an image a project with a colour reads as having none.
-- * Metadata-only ALTER: no default, no NOT NULL, no backfill, no index.
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0012_project_color.sql.

ALTER TABLE brain_projects ADD COLUMN IF NOT EXISTS color text;
