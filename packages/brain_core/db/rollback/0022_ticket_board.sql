-- rollback/0022_ticket_board.sql — undo migrations/0022_ticket_board.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0022_ticket_board.sql

DROP INDEX IF EXISTS brain_tickets_board_idx;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS agent_prompt;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS rank;
DELETE FROM schema_migrations WHERE version = '0022_ticket_board';
