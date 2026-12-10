-- rollback/0030_google_drive.sql — undo migrations/0030_google_drive.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0030_google_drive.sql
--
-- What is lost: which Drive folders were linked and the sync status. The documents already indexed stay in
-- the search index until the next ingest cycle removes them. Nothing at Google is touched.

DROP TABLE IF EXISTS brain_google_drive_folders;
DELETE FROM schema_migrations WHERE version = '0030_google_drive';
