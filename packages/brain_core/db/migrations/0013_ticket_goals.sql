-- 0013_ticket_goals.sql
--
-- Project goals for work-space projects (SPEC §106.1).
--
-- What it does, and why it is safe on a live database:
--
-- * NEW TABLE ONLY. No ALTER of existing tables except for one nullable column
--   on brain_tickets: nothing takes a lock on a table an older image uses.
-- * IDEMPOTENT. IF NOT EXISTS everywhere; a second run is a no-op.
-- * NOTHING USES IT UNTIL GOALS_ENABLED. The routes that read and write goals
--   answer 404 `goals.unavailable` while the flag is off, and ticket.goal_id
--   validation works only when the flag is on.
-- * REVERSIBLE. ../rollback/0013_ticket_goals.sql drops exactly these tables
--   and columns.

-- ---------------------------------------------------------------------------
-- Project Goals: numbered targets the project's tickets work towards.
-- ---------------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS brain_project_goals (
    id            text PRIMARY KEY CHECK (id ~ '^tg_[0-9A-HJKMNP-TV-Z]{26}$'),
    project_id    text NOT NULL REFERENCES brain_projects(id) ON DELETE CASCADE,
    title         text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    description   text NOT NULL DEFAULT '' CHECK (octet_length(description) <= 4000),
    target_date   date,
    status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active','done','dropped')),
    position      smallint NOT NULL DEFAULT 0,
    created_by    text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS brain_project_goals_project_idx
    ON brain_project_goals (project_id, position, created_at DESC);

-- Link tickets to goals: a ticket can serve exactly one goal, a goal may have
-- many tickets. Null means the ticket is not linked to any goal.
ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS goal_id text REFERENCES brain_project_goals(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS brain_tickets_goal_idx
    ON brain_tickets (goal_id) WHERE goal_id IS NOT NULL;
