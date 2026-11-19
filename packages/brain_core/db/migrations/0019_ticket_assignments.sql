-- 0019_ticket_assignments.sql
--
-- One assignment record per hand-off of ticket work between agents (SPEC §427): who asked, who works,
-- in which mode, what came out; a tree per ticket (root_id, parent_id, depth). The events of the trail
-- are rows of the existing brain_ticket_events (kind handoff.*), so there is no second events table.
--
-- NEW TABLE and indexes only; nothing is backfilled and older images ignore it. IDEMPOTENT.
-- REVERSIBLE: ../rollback/0019_ticket_assignments.sql. Not applied automatically: run migrate.py (see README).
-- The feature behind it is off until AGENT_HANDOFF_RECORD=1.

CREATE TABLE IF NOT EXISTS brain_ticket_assignments (
    id          text PRIMARY KEY CHECK (id ~ '^as_[0-9A-HJKMNP-TV-Z]{26}$'),
    ticket_id   text NOT NULL REFERENCES brain_tickets(id) ON DELETE CASCADE,
    root_id     text NOT NULL,
    parent_id   text REFERENCES brain_ticket_assignments(id) ON DELETE CASCADE,
    depth       int  NOT NULL DEFAULT 1 CHECK (depth BETWEEN 1 AND 10),
    origin      text NOT NULL CHECK (origin IN ('person','routine','outside')),
    requester   text NOT NULL,
    assignee    text NOT NULL,
    mode        text NOT NULL CHECK (mode IN ('work','consult','notify')),
    status      text NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','blocked','done','failed','cancelled')),
    outcome     text,
    result      text,
    restarts    int  NOT NULL DEFAULT 0 CHECK (restarts BETWEEN 0 AND 1),
    done_when   text,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS brain_ticket_assignments_ticket
    ON brain_ticket_assignments (ticket_id);
CREATE INDEX IF NOT EXISTS brain_ticket_assignments_assignee
    ON brain_ticket_assignments (assignee, status);
CREATE INDEX IF NOT EXISTS brain_ticket_assignments_parent
    ON brain_ticket_assignments (parent_id) WHERE parent_id IS NOT NULL;
