-- 0006_spaces.sql
--
-- Spaces, Phase 1 PR 1: the schema and the personal-space backfill.
-- Design: docs/design/spaces-and-work.md §2.3 (data model), §2.8 M1 (migration),
-- §3.3 (admin_read_all); decision record: docs/adr/0002-spaces-and-native-ticketing.md.
--
-- What it does, and why it is safe on a live database:
--
-- * ADDITIVE ONLY. New tables, two new columns on existing tables (one nullable,
--   one with a constant default), indexes and CHECKs on the NEW tables only.
--   No existing row is rewritten, no existing constraint is touched. Old images
--   select and insert named columns (registry(), the mcp_tokens INSERTs, the
--   brain_users INSERTs), so they keep working against this schema unchanged.
-- * IDEMPOTENT. IF NOT EXISTS everywhere, constraints through pg_constraint
--   checks, the backfill with ON CONFLICT DO NOTHING: a second run is a no-op.
-- * NOTHING READS IT YET. The tables are used from Phase 1 PR 2 on, behind
--   SPACES_ENABLED (default off). Until then a work space cannot even exist:
--   the backfill creates personal spaces only.
-- * REVERSIBLE. ../rollback/0006_spaces.sql drops exactly what this file adds
--   (see db/README.md, «Rollback di 0006»). Rolling back the code needs no
--   schema change at all: the previous image ignores these tables.
--
-- The model, in one paragraph. A space is personal (one per person, id
-- `personal:<user_id>`, scope = the person's own registry row: it IS today's
-- experience) or work (id `ws_<ulid>`, scope = a registry row with
-- kind='work', named `w-<8 base32>`). A work scope is a scope like `family`
-- whose membership lives ONLY in brain_space_members, never in
-- brain_scope_grants / brain_user_groups: that is what keeps it out of
-- merge_scopes() and out of every token issued today (§2.1 rule 3).
-- brain_users.kind is free text (no CHECK), so the new value 'work' needs no DDL.


-- ---------------------------------------------------------------------------
-- brain_settings: created by mem0-api's _ensure_users_tables(), not by a
-- migration. Repeated here, identical, because the backfill below writes one
-- row into it and a migration must not depend on a service having started.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_settings (
    key        text PRIMARY KEY,
    value      jsonb NOT NULL DEFAULT '{}',
    updated_at timestamptz NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------------
-- Spaces
-- ---------------------------------------------------------------------------
--
-- scope_id ON DELETE CASCADE (the design sketch had no action): a personal
-- space is derived from its person, and deleting a registry row must keep
-- succeeding for old images exactly as it does today. A work space with
-- projects is still protected, by brain_projects.space_id (no cascade).

CREATE TABLE IF NOT EXISTS brain_spaces (
    id           text NOT NULL,
    kind         text NOT NULL,
    scope_id     text NOT NULL,
    name         text NOT NULL,
    slug         text,
    color        text,
    icon         text,
    instructions text NOT NULL DEFAULT '',
    settings     jsonb NOT NULL DEFAULT '{}',
    status       text NOT NULL DEFAULT 'active',
    home_server  text,
    created_by   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT brain_spaces_pkey PRIMARY KEY (id),
    CONSTRAINT brain_spaces_scope_id_key UNIQUE (scope_id),
    CONSTRAINT brain_spaces_kind_chk CHECK (kind IN ('personal', 'work')),
    CONSTRAINT brain_spaces_status_chk CHECK (status IN ('active', 'archived')),
    -- The id says the kind: `personal:<scope>` is computable by any service
    -- without a lookup (§2.2), so it must never disagree with scope_id.
    CONSTRAINT brain_spaces_id_chk CHECK (
        (kind = 'personal' AND id = 'personal:' || scope_id)
        OR (kind = 'work' AND id LIKE 'ws\_%' ESCAPE '\')),
    CONSTRAINT brain_spaces_scope_id_fkey
        FOREIGN KEY (scope_id) REFERENCES brain_users (user_id) ON DELETE CASCADE
);

-- Slug unique among WORK spaces only: personal spaces have none.
CREATE UNIQUE INDEX IF NOT EXISTS brain_spaces_work_slug_uq
    ON brain_spaces (slug) WHERE kind = 'work' AND slug IS NOT NULL;

CREATE TABLE IF NOT EXISTS brain_space_members (
    space_id      text NOT NULL,
    user_id       text NOT NULL,
    role          text NOT NULL,
    project_scope text NOT NULL DEFAULT 'all',
    limits        jsonb NOT NULL DEFAULT '{}',
    invited_by    text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz,
    CONSTRAINT brain_space_members_pkey PRIMARY KEY (space_id, user_id),
    CONSTRAINT brain_space_members_role_chk
        CHECK (role IN ('owner', 'admin', 'member', 'guest', 'service')),
    CONSTRAINT brain_space_members_project_scope_chk
        CHECK (project_scope IN ('all', 'selected')),
    -- Guests are always project-scoped (§1, §3.4).
    CONSTRAINT brain_space_members_guest_selected_chk
        CHECK (role <> 'guest' OR project_scope = 'selected'),
    CONSTRAINT brain_space_members_space_id_fkey
        FOREIGN KEY (space_id) REFERENCES brain_spaces (id) ON DELETE CASCADE,
    CONSTRAINT brain_space_members_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES brain_users (user_id) ON DELETE CASCADE
);

-- "Which spaces is this person in?": the direction every request resolves.
CREATE INDEX IF NOT EXISTS brain_space_members_user_idx
    ON brain_space_members (user_id);


-- ---------------------------------------------------------------------------
-- Projects (tables only: the API, the legacy copy and the links arrive in
-- Phase 1 PR 4/5; the legacy `projects` table is not touched)
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_projects (
    id           text NOT NULL,
    space_id     text NOT NULL,
    slug         text NOT NULL,
    key          text,
    name         text NOT NULL,
    description  text,
    instructions text NOT NULL DEFAULT '',
    status       text NOT NULL DEFAULT 'active',
    legacy_slug  text,
    created_by   text,
    created_at   timestamptz NOT NULL DEFAULT now(),
    updated_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT brain_projects_pkey PRIMARY KEY (id),
    CONSTRAINT brain_projects_space_slug_key UNIQUE (space_id, slug),
    CONSTRAINT brain_projects_space_key_key UNIQUE (space_id, key),
    CONSTRAINT brain_projects_status_chk CHECK (status IN ('active', 'paused', 'archived')),
    -- No ON DELETE: a space that still has projects cannot vanish by accident.
    CONSTRAINT brain_projects_space_id_fkey
        FOREIGN KEY (space_id) REFERENCES brain_spaces (id)
);

CREATE TABLE IF NOT EXISTS brain_project_links (
    project_id text NOT NULL,
    kind       text NOT NULL,
    ref        text NOT NULL,
    meta       jsonb NOT NULL DEFAULT '{}',
    role       text,
    mirror_of  text,
    CONSTRAINT brain_project_links_pkey PRIMARY KEY (project_id, kind, ref),
    CONSTRAINT brain_project_links_role_chk
        CHECK (role IS NULL OR role IN ('primary', 'mirror')),
    CONSTRAINT brain_project_links_mirror_chk
        CHECK (mirror_of IS NULL OR role = 'mirror'),
    CONSTRAINT brain_project_links_project_id_fkey
        FOREIGN KEY (project_id) REFERENCES brain_projects (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS brain_project_members (
    project_id text NOT NULL,
    user_id    text NOT NULL,
    role       text NOT NULL DEFAULT 'member',
    CONSTRAINT brain_project_members_pkey PRIMARY KEY (project_id, user_id),
    CONSTRAINT brain_project_members_role_chk
        CHECK (role IN ('admin', 'member', 'guest', 'guest_readonly')),
    CONSTRAINT brain_project_members_project_id_fkey
        FOREIGN KEY (project_id) REFERENCES brain_projects (id) ON DELETE CASCADE,
    CONSTRAINT brain_project_members_user_id_fkey
        FOREIGN KEY (user_id) REFERENCES brain_users (user_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS brain_project_members_user_idx
    ON brain_project_members (user_id);


-- ---------------------------------------------------------------------------
-- Space audit (names only, never values or secrets). No foreign key on
-- space_id, deliberately: the audit of a deleted space is exactly when it is
-- needed (same reasoning as insight_dismissals in 0004).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_space_audit (
    id         bigserial,
    space_id   text NOT NULL,
    actor      text NOT NULL,
    via        text,
    action     text NOT NULL,
    target     text,
    detail     jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT brain_space_audit_pkey PRIMARY KEY (id)
);

CREATE INDEX IF NOT EXISTS brain_space_audit_space_idx
    ON brain_space_audit (space_id, created_at DESC);


-- ---------------------------------------------------------------------------
-- Columns on existing tables
-- ---------------------------------------------------------------------------
--
-- mcp_tokens.space_id: nullable; NULL = today's behaviour (not bound to a
-- space). Used from Phase 1 PR 3.
ALTER TABLE mcp_tokens ADD COLUMN IF NOT EXISTS space_id text;

-- brain_users.account_type: 'member' for everybody that exists today; 'guest'
-- arrives with Phase 4. A constant default is a catalogue-only change on
-- Postgres >= 11 (no table rewrite), and old images inserting named columns
-- get the default.
ALTER TABLE brain_users ADD COLUMN IF NOT EXISTS account_type text NOT NULL DEFAULT 'member';

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint
                    WHERE conname = 'brain_users_account_type_chk') THEN
        ALTER TABLE brain_users
            ADD CONSTRAINT brain_users_account_type_chk
            CHECK (account_type IN ('member', 'guest'));
    END IF;
END $$;


-- ---------------------------------------------------------------------------
-- Backfill 1: one personal space per active person, the person as its owner
-- ---------------------------------------------------------------------------
--
-- Idempotent (ON CONFLICT DO NOTHING on the primary key and on scope_id). Only
-- kind='human': shared accounts (household groups) stay groups INSIDE personal
-- spaces (§1), agents are scopes, not people. A person activated later gets
-- their personal space from code (the id is computable: personal:<user_id>).
-- The stored name is a fallback; clients label the personal space by kind.

INSERT INTO brain_spaces (id, kind, scope_id, name, created_by)
SELECT 'personal:' || u.user_id, 'personal', u.user_id, 'Personale',
       'migration:0006_spaces'
  FROM brain_users u
 WHERE u.kind = 'human'
   AND u.active
    ON CONFLICT DO NOTHING;

INSERT INTO brain_space_members (space_id, user_id, role, project_scope, invited_by)
SELECT s.id, s.scope_id, 'owner', 'all', 'migration:0006_spaces'
  FROM brain_spaces s
 WHERE s.kind = 'personal'
    ON CONFLICT DO NOTHING;


-- ---------------------------------------------------------------------------
-- Backfill 2: spaces.admin_read_all, decided ONCE, at the first start of
-- Phase 1 (§3.3): on when the registry has exactly one active administrator
-- and that administrator is a person (a single-owner install), off otherwise.
-- ---------------------------------------------------------------------------
--
-- Written once and never recomputed: adding a second administrator later must
-- not flip what the owner already saw and accepted. The same rule lives in
-- brain_core.scopes.spaces.default_admin_read_all() for an install where this
-- row is missing (e.g. brain_settings cleared by hand). An administrator
-- changes it from Sistema -> Spazi (Phase 1 PR 2), audited.

INSERT INTO brain_settings (key, value)
SELECT 'spaces.admin_read_all',
       jsonb_build_object(
           'value', (SELECT count(*) = 1 AND bool_and(kind = 'human')
                       FROM brain_users WHERE active AND is_admin),
           'source', 'migration:0006_spaces')
    ON CONFLICT (key) DO NOTHING;
