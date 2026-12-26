-- 0044_adopt_ensure_tables.sql
--
-- Six Postgres tables were created only by the services' own start-up code (`CREATE TABLE IF NOT EXISTS`
-- inside `ensure_*` / `_ensure_*` helpers), so a database restored from a dump taken before the first use,
-- or a fresh one inspected before any service touched it, had no record of them and no version to compare
-- against. This migration declares them in the versioned history. The statements are the same ones the
-- helpers run, so on an installation that already has the tables it changes nothing; the helpers stay
-- (they are no-ops once the tables exist) so an image older than this migration still works.
--
--   brain_admin_audit            who changed whose configuration (never values)
--   brain_impersonation          «configura come» sessions
--   brain_transformations        named prompts applied to documents, and their results
--   brain_transformation_results
--   app_pairing                  one-time codes that hand an app its token
--   brain_project_moves          the journal of project moves between spaces
--
-- IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0044_adopt_ensure_tables.sql.

CREATE TABLE IF NOT EXISTS brain_admin_audit (
    id      BIGSERIAL PRIMARY KEY,
    at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    actor   TEXT NOT NULL,
    via     TEXT NOT NULL DEFAULT '',
    target  TEXT NOT NULL,
    action  TEXT NOT NULL,
    detail  JSONB NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS brain_admin_audit_target_at ON brain_admin_audit(target, at DESC);

CREATE TABLE IF NOT EXISTS brain_impersonation (
    id              TEXT PRIMARY KEY,
    token_hash      TEXT NOT NULL UNIQUE,
    admin           TEXT NOT NULL,
    target          TEXT NOT NULL,
    started_at      DOUBLE PRECISION NOT NULL,
    last_seen       DOUBLE PRECISION NOT NULL,
    hard_expires_at DOUBLE PRECISION NOT NULL,
    ended_at        DOUBLE PRECISION,
    end_reason      TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS brain_impersonation_admin ON brain_impersonation(admin) WHERE ended_at IS NULL;

CREATE TABLE IF NOT EXISTS brain_transformations (
    slug        TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    prompt      TEXT NOT NULL,
    output_kind TEXT NOT NULL DEFAULT 'text',
    enabled     BOOLEAN NOT NULL DEFAULT true,
    created_at  TIMESTAMPTZ DEFAULT now(),
    updated_at  TIMESTAMPTZ DEFAULT now());

CREATE TABLE IF NOT EXISTS brain_transformation_results (
    id          BIGSERIAL PRIMARY KEY,
    slug        TEXT NOT NULL REFERENCES brain_transformations(slug) ON DELETE CASCADE,
    doc_id      TEXT NOT NULL,
    output      TEXT NOT NULL,
    model       TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ DEFAULT now(),
    UNIQUE (slug, doc_id));

-- token_id points at mcp_tokens.id (no FK, as in the helper: the sweep deletes both sides by hand).
CREATE TABLE IF NOT EXISTS app_pairing (
    code_hash  TEXT PRIMARY KEY,
    token_id   INTEGER NOT NULL,
    sealed     TEXT,
    name       TEXT NOT NULL,
    label      TEXT,
    created_by TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL,
    used_at    TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS brain_project_moves (
    id text PRIMARY KEY, project_id text NOT NULL, slug text NOT NULL,
    source_space_id text NOT NULL, target_space_id text NOT NULL,
    source_scope text NOT NULL, target_scope text NOT NULL,
    actor text NOT NULL, status text NOT NULL,
    reverse_of text, plan_id text,
    options jsonb NOT NULL DEFAULT '{}', counts jsonb NOT NULL DEFAULT '{}',
    record jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz);
CREATE UNIQUE INDEX IF NOT EXISTS brain_project_moves_open
    ON brain_project_moves (project_id) WHERE status <> 'done';
