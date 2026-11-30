-- 0022_ticket_board.sql
--
-- Project board on work tickets (SPEC §778.3): the order of a card inside its
-- column and the extra instructions for the agent.
--
-- Safe on a live database:
-- * TWO NULLABLE COLUMNS, no default, no backfill: ADD COLUMN of a nullable
--   column without a default is a catalogue change only (no table rewrite);
--   older images ignore the columns.
-- * IDEMPOTENT. IF NOT EXISTS everywhere; a second run is a no-op.
-- * NOTHING USES IT UNTIL THE BOARD IS ON. The board routes answer 503
--   `board.unavailable` while the columns are missing.
-- * REVERSIBLE. ../rollback/0022_ticket_board.sql drops exactly these.

ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS rank text;
ALTER TABLE brain_tickets ADD COLUMN IF NOT EXISTS agent_prompt text
    CHECK (agent_prompt IS NULL OR octet_length(agent_prompt) <= 8192);

CREATE INDEX IF NOT EXISTS brain_tickets_board_idx
    ON brain_tickets (project_id, status, rank);
