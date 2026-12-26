-- rollback/0044_adopt_ensure_tables.sql — undo migrations/0044_adopt_ensure_tables.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0044_adopt_ensure_tables.sql
--
-- What is lost: the configuration audit trail, open «configura come» sessions, saved transformations and their
-- results, pending app pairing codes, and the project-move journal. Images older than 0044 recreate the empty
-- tables on first use. Restore from backup if the contents matter.

DROP TABLE IF EXISTS brain_transformation_results;
DROP TABLE IF EXISTS brain_transformations;
DROP TABLE IF EXISTS brain_project_moves;
DROP TABLE IF EXISTS app_pairing;
DROP TABLE IF EXISTS brain_impersonation;
DROP TABLE IF EXISTS brain_admin_audit;

DELETE FROM schema_migrations WHERE version = '0044_adopt_ensure_tables';
