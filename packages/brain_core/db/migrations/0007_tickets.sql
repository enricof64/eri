-- 0007_tickets.sql
--
-- Second Brain Work, Phase 2 PR 1: native tickets of a project in a work space.
-- Design: docs/design/work-phase2.md §2 (model), §3 (storage); decision record:
-- docs/adr/0003-work-tickets-in-postgres-and-sync.md. SPEC §58.
--
-- What it does, and why it is safe on a live database:
--
-- * NEW TABLES ONLY. No ALTER of any existing table, no backfill: nothing takes
--   a lock on a table an older image uses, and older images never read these.
-- * IDEMPOTENT. IF NOT EXISTS everywhere; a second run is a no-op.
-- * NOTHING USES IT UNTIL SPACES_ENABLED. The routes that read and write these
--   tables answer 404 `spaces.disabled` while the flag is off, and tickets exist
--   in work spaces only.
-- * REVERSIBLE. ../rollback/0007_tickets.sql drops exactly these tables.
--
-- The space of a ticket is its project's (brain_projects.space_id): there is no
-- space_id column to keep in step, so moving a project (SPEC §57) carries its
-- tickets and a ticket can never be found through another space. A project
-- with tickets cannot be deleted (no cascade on project_id): the API answers
-- 409 `project.has_tickets`.


-- ---------------------------------------------------------------------------
-- Per-project counter: ACME-1, ACME-2… Numbers are never reused, not even after
-- a delete (old references keep pointing at nothing rather than at another
-- ticket).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_ticket_counters (
    project_id  text PRIMARY KEY REFERENCES brain_projects(id) ON DELETE CASCADE,
    next_number integer NOT NULL DEFAULT 1 CHECK (next_number >= 1)
);


-- ---------------------------------------------------------------------------
-- Workflow: rows only for a project that customised it; otherwise the default
-- of brain_core.scopes.tickets.DEFAULT_WORKFLOW applies (never stored).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_ticket_statuses (
    project_id text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    id         text NOT NULL CHECK (id ~ '^[a-z][a-z0-9_]{1,31}$'),
    name       text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40),
    category   text NOT NULL CHECK (category IN
                   ('backlog','unstarted','started','review','done','cancelled')),
    position   smallint NOT NULL DEFAULT 0,
    PRIMARY KEY (project_id, id)
);


-- ---------------------------------------------------------------------------
-- Label catalogue of a project (colours). Tickets carry label NAMES (text[]),
-- which is also how trackers match them.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_ticket_labels (
    project_id text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    name       text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 50),
    color      text CHECK (color IS NULL OR color ~ '^#[0-9a-f]{6}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, name)
);


-- ---------------------------------------------------------------------------
-- Tickets
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_tickets (
    id                text PRIMARY KEY CHECK (id ~ '^tk_[0-9A-HJKMNP-TV-Z]{26}$'),
    project_id        text NOT NULL REFERENCES brain_projects(id),
    number            integer NOT NULL CHECK (number >= 1),
    type              text NOT NULL DEFAULT 'task'
                          CHECK (type IN ('bug','feature','task','chore','question')),
    title             text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 200),
    body              text NOT NULL DEFAULT '' CHECK (octet_length(body) <= 65536),
    status            text NOT NULL,
    status_category   text NOT NULL CHECK (status_category IN
                          ('backlog','unstarted','started','review','done','cancelled')),
    priority          text NOT NULL DEFAULT 'none'
                          CHECK (priority IN ('none','low','medium','high','urgent')),
    assignee          text,
    assignee_external text,
    reporter          text NOT NULL,
    reporter_external text,
    labels            text[] NOT NULL DEFAULT '{}',
    parent_id         text REFERENCES brain_tickets(id) ON DELETE SET NULL,
    due               date,
    estimate          smallint CHECK (estimate IS NULL OR estimate BETWEEN 0 AND 1000),
    origin            text NOT NULL DEFAULT 'native',
    trust             text NOT NULL DEFAULT 'member' CHECK (trust IN ('member','guest','external')),
    version           integer NOT NULL DEFAULT 1,
    idempotency_key   text CHECK (idempotency_key IS NULL OR char_length(idempotency_key) <= 100),
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    closed_at         timestamptz,
    search            tsvector GENERATED ALWAYS AS
                          (to_tsvector('simple', title || ' ' || body)) STORED,
    UNIQUE (project_id, number)
);

CREATE INDEX IF NOT EXISTS brain_tickets_project_idx
    ON brain_tickets (project_id, status_category, updated_at DESC);
CREATE INDEX IF NOT EXISTS brain_tickets_updated_idx
    ON brain_tickets (updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS brain_tickets_assignee_idx
    ON brain_tickets (assignee) WHERE assignee IS NOT NULL;
CREATE INDEX IF NOT EXISTS brain_tickets_labels_idx ON brain_tickets USING gin (labels);
CREATE INDEX IF NOT EXISTS brain_tickets_search_idx ON brain_tickets USING gin (search);
CREATE INDEX IF NOT EXISTS brain_tickets_parent_idx
    ON brain_tickets (parent_id) WHERE parent_id IS NOT NULL;
-- A retried create (phone outbox, an agent) returns the first ticket.
CREATE UNIQUE INDEX IF NOT EXISTS brain_tickets_idempotency_idx
    ON brain_tickets (project_id, reporter, idempotency_key) WHERE idempotency_key IS NOT NULL;


-- ---------------------------------------------------------------------------
-- Comments
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_ticket_comments (
    id              text PRIMARY KEY CHECK (id ~ '^tc_[0-9A-HJKMNP-TV-Z]{26}$'),
    ticket_id       text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
    author          text NOT NULL,
    author_external text,
    body            text NOT NULL CHECK (octet_length(body) BETWEEN 1 AND 65536),
    origin          text NOT NULL DEFAULT 'native',
    trust           text NOT NULL DEFAULT 'member' CHECK (trust IN ('member','guest','external')),
    created_at      timestamptz NOT NULL DEFAULT now(),
    edited_at       timestamptz
);

CREATE INDEX IF NOT EXISTS brain_ticket_comments_ticket_idx
    ON brain_ticket_comments (ticket_id, created_at, id);


-- ---------------------------------------------------------------------------
-- Links: ticket → PR, commit, branch, chat, ERI Code session, artifact, doc,
-- decision, another ticket, a URL. `ref` is never a secret (the API refuses
-- URLs with credentials).
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_ticket_links (
    ticket_id  text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
    kind       text NOT NULL CHECK (kind IN ('pr','commit','branch','conversation','code_session',
                                             'artifact','doc','decision','ticket','url')),
    ref        text NOT NULL CHECK (char_length(ref) BETWEEN 1 AND 500),
    relation   text CHECK (relation IS NULL OR relation IN
                               ('relates','blocks','blocked_by','duplicates')),
    meta       jsonb NOT NULL DEFAULT '{}',
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (ticket_id, kind, ref)
);


-- ---------------------------------------------------------------------------
-- Events: append-only timeline, audit trail and (Phase 2 PR 9) the cursor of
-- the outbound sync. `diff` holds field NAMES, and the new values of the
-- non-text fields only (status, priority, assignee, labels…): title and body
-- are never copied here. project_id is kept so the feed of a space is one
-- indexed join.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_ticket_events (
    seq        bigserial PRIMARY KEY,
    ticket_id  text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
    project_id text NOT NULL,
    actor      text NOT NULL,
    via        text,
    kind       text NOT NULL,
    diff       jsonb NOT NULL DEFAULT '{}',
    at         timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS brain_ticket_events_ticket_idx ON brain_ticket_events (ticket_id, seq);
CREATE INDEX IF NOT EXISTS brain_ticket_events_project_idx ON brain_ticket_events (project_id, seq);
