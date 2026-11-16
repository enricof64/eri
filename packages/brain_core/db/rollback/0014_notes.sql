-- rollback/0014_notes.sql — undo migrations/0014_notes.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0014_notes.sql
--
-- What is lost: every note, image and drawing of the people who use ERI Note
-- without Nextcloud, and the record of which store each person is on. Migrate
-- them to Nextcloud first (python -m assist.notes_migrate) or export them.
-- Nothing else in the database refers to these tables.

DROP TABLE IF EXISTS brain_note_files;
DROP TABLE IF EXISTS brain_notes;
DROP TABLE IF EXISTS brain_notes_backend;

DELETE FROM schema_migrations WHERE version = '0014_notes';
