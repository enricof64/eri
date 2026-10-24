-- 0008_project_docs.sql
--
-- Second Brain Work, Phase 2 PR 3: decisions and documents of a project, and the
-- metadata of files attached to tickets. Design: docs/design/work-phase2.md §2
-- (attachments), §9 (project hub); SPEC §61.
--
-- * NEW TABLES ONLY: no ALTER of an existing table, no backfill; older images never
--   read these. IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0008_project_docs.sql.
-- * Like tickets (0007), a document belongs to a project and its space is the
--   project's; no cascade from brain_projects (a project with documents is not
--   deleted: 409 project.has_docs).
-- * The BYTES of an attachment are not here: brain-assist keeps them on disk under
--   the space; this table is what the API checks before serving them.


CREATE TABLE IF NOT EXISTS brain_project_docs (
    id          text PRIMARY KEY CHECK (id ~ '^pd_[0-9A-HJKMNP-TV-Z]{26}$'),
    project_id  text NOT NULL REFERENCES brain_projects(id),
    kind        text NOT NULL CHECK (kind IN ('decision','doc')),
    number      integer NOT NULL CHECK (number >= 1),
    title       text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
    body        text NOT NULL DEFAULT '' CHECK (octet_length(body) <= 262144),
    status      text NOT NULL CHECK (status IN ('proposed','accepted','superseded','rejected',
                                                'draft','published')),
    supersedes  text REFERENCES brain_project_docs(id) ON DELETE SET NULL,
    author      text NOT NULL,
    updated_by  text,
    version     integer NOT NULL DEFAULT 1,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now(),
    search      tsvector GENERATED ALWAYS AS (to_tsvector('simple', title || ' ' || body)) STORED,
    UNIQUE (project_id, kind, number)
);

CREATE INDEX IF NOT EXISTS brain_project_docs_project_idx
    ON brain_project_docs (project_id, kind, updated_at DESC);
CREATE INDEX IF NOT EXISTS brain_project_docs_search_idx ON brain_project_docs USING gin (search);


CREATE TABLE IF NOT EXISTS brain_ticket_attachments (
    id          text PRIMARY KEY CHECK (id ~ '^ta_[0-9A-HJKMNP-TV-Z]{26}$'),
    ticket_id   text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
    comment_id  text REFERENCES brain_ticket_comments(id) ON DELETE CASCADE,
    name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 200),
    mime        text NOT NULL CHECK (char_length(mime) BETWEEN 1 AND 100),
    size        bigint NOT NULL CHECK (size >= 0 AND size <= 104857600),
    sha256      text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    uploaded_by text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS brain_ticket_attachments_ticket_idx
    ON brain_ticket_attachments (ticket_id, created_at);
