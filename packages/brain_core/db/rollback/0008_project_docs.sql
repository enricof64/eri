-- rollback/0008_project_docs.sql — undo migrations/0008_project_docs.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0008_project_docs.sql
--
-- What is lost: every decision and document of every project, and the metadata of
-- ticket attachments (their files stay on brain-assist's disk, unreachable).
-- Take a dump first. Run it BEFORE rollback/0007_tickets.sql if both must go.

DROP TABLE IF EXISTS brain_ticket_attachments;
DROP TABLE IF EXISTS brain_project_docs;

DELETE FROM schema_migrations WHERE version = '0008_project_docs';
