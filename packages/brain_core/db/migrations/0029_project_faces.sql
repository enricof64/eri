-- 0029_project_faces.sql
--
-- A project is a SET of faces (code, business plan, launch, comms, ...), not one
-- kind. Design: docs/design/2026-12-05-business-projects.md (data model).
--
-- * NEW TABLES ONLY: no ALTER of an existing table, no backfill. A project with no
--   rows here is a general project (old clients and old rows keep their meaning).
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0029_project_faces.sql.
-- * The face NAME is checked as a slug here and against the vocabulary in
--   brain_core.scopes.project_templates, so a new face needs no migration.
-- * brain_project_template_runs records which face templates were applied, so
--   applying is once per face and a retry is a no-op. It also lists what was
--   created (ids only) so the application can be undone.
-- * ON DELETE CASCADE from brain_projects (like goals, 0007): faces and template runs are
--   bookkeeping, not user content, so they must never block deleting a project. The
--   documents and goals a template created are ordinary rows with their own rules.
-- * Numbered 0029: 0028 is taken by the memory shadow migration (#1106).

CREATE TABLE IF NOT EXISTS brain_project_faces (
    project_id  text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    face        text NOT NULL CHECK (face ~ '^[a-z][a-z0-9_]{1,31}$'),
    added_by    text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, face)
);

CREATE TABLE IF NOT EXISTS brain_project_template_runs (
    project_id  text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    face        text NOT NULL CHECK (face ~ '^[a-z][a-z0-9_]{1,31}$'),
    applied_by  text NOT NULL,
    created     text NOT NULL DEFAULT '{}' CHECK (octet_length(created) <= 65536),
    created_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, face)
);
