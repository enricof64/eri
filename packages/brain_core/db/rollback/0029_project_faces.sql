-- rollback/0029_project_faces.sql — undo migrations/0029_project_faces.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0029_project_faces.sql
--
-- What is lost: which faces each project has and which templates were applied. The
-- documents, goals and milestones a template created stay (they are ordinary rows).

DROP TABLE IF EXISTS brain_project_template_runs;
DROP TABLE IF EXISTS brain_project_faces;

DELETE FROM schema_migrations WHERE version = '0029_project_faces';
