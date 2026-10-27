-- rollback/0013_ticket_goals.sql — undo migrations/0013_ticket_goals.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0013_ticket_goals.sql

DROP INDEX IF EXISTS brain_tickets_goal_idx;
ALTER TABLE brain_tickets DROP COLUMN IF EXISTS goal_id;
DROP INDEX IF EXISTS brain_project_goals_project_idx;
DROP TABLE IF EXISTS brain_project_goals;
DELETE FROM schema_migrations WHERE version = '0013_ticket_goals';
