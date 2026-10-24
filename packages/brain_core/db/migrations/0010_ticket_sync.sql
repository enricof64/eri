-- 0010_ticket_sync.sql
--
-- Second Brain Work, Phase 2 PR 9: the tables of tracker sync (GitHub Issues first;
-- Forgejo, Linear, Jira later through the same provider interface). Design:
-- docs/design/work-phase2.md §6; SPEC §68.
--
-- * NEW TABLES ONLY: no ALTER, no backfill, nothing an older image reads.
-- * IDEMPOTENT (IF NOT EXISTS). REVERSIBLE: ../rollback/0010_ticket_sync.sql.
-- * The tracker credentials are NOT here: they stay in brain-assist (§54.7).


-- A ticket ↔ a remote issue (one each way), and the snapshot of the mapped
-- fields at the last successful sync: the base of the three-way merge.
CREATE TABLE IF NOT EXISTS brain_ticket_remote (
    ticket_id         text PRIMARY KEY REFERENCES brain_tickets(id) ON DELETE CASCADE,
    project_id        text NOT NULL,
    provider          text NOT NULL,
    repo_key          text NOT NULL,
    remote_id         text NOT NULL,
    remote_number     integer NOT NULL,
    remote_url        text,
    remote_updated_at timestamptz,
    synced            jsonb NOT NULL DEFAULT '{}',
    last_pushed_hash  text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    UNIQUE (provider, remote_id),
    UNIQUE (provider, repo_key, remote_number)
);

CREATE TABLE IF NOT EXISTS brain_comment_remote (
    comment_id        text PRIMARY KEY REFERENCES brain_ticket_comments(id) ON DELETE CASCADE,
    ticket_id         text NOT NULL,
    provider          text NOT NULL,
    remote_id         text NOT NULL,
    remote_updated_at timestamptz,
    synced_hash       text,
    UNIQUE (provider, remote_id)
);

-- Per tracker (project + linked repo): cursors, ETags, pause reason, last error
-- (a code, never a response body).
CREATE TABLE IF NOT EXISTS brain_sync_state (
    project_id    text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    link_ref      text NOT NULL,
    provider      text NOT NULL,
    cursors       jsonb NOT NULL DEFAULT '{}',
    etags         jsonb NOT NULL DEFAULT '{}',
    imported_at   timestamptz,
    paused_reason text,
    last_error    text,
    last_run_at   timestamptz,
    updated_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (project_id, link_ref)
);

-- Outbound changes, written in the same transaction as the local change (PR 10).
CREATE TABLE IF NOT EXISTS brain_sync_outbox (
    id          bigserial PRIMARY KEY,
    ticket_id   text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
    op          text NOT NULL,
    fields      jsonb NOT NULL DEFAULT '{}',
    state       text NOT NULL DEFAULT 'pending',
    attempts    integer NOT NULL DEFAULT 0,
    next_at     timestamptz NOT NULL DEFAULT now(),
    approval_id text,
    last_error  text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS brain_sync_outbox_due_idx ON brain_sync_outbox (state, next_at);

-- Webhook deliveries already handled (PR 11), pruned after 7 days.
CREATE TABLE IF NOT EXISTS brain_sync_deliveries (
    provider    text NOT NULL,
    delivery_id text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (provider, delivery_id)
);

-- A remote login ↔ a member of the space (set by its owners/admins).
CREATE TABLE IF NOT EXISTS brain_sync_identities (
    space_id   text NOT NULL REFERENCES brain_spaces(id) ON DELETE CASCADE,
    provider   text NOT NULL,
    login      text NOT NULL,
    user_id    text NOT NULL,
    created_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (space_id, provider, login)
);
