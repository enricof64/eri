-- rollback/0041_notes_files_backend.sql — undo migrations/0041_notes_files_backend.sql. NOT run by migrate.py.
--
--   psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction \
--        -f packages/brain_core/db/rollback/0041_notes_files_backend.sql
--
-- It REFUSES while somebody's notes are on `files`: their notes are files in ERI Files, and the old constraint would
-- not accept the record. Move them back first (`python -m assist.notes_migrate --user <id> --to internal`).

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM brain_notes_backend WHERE backend = 'files') THEN
        RAISE EXCEPTION 'someone is on the files notes provider: move them back before rolling back 0041';
    END IF;
END $$;

ALTER TABLE brain_notes_backend DROP CONSTRAINT IF EXISTS brain_notes_backend_backend_check;
ALTER TABLE brain_notes_backend
    ADD CONSTRAINT brain_notes_backend_backend_check CHECK (backend IN ('internal', 'nextcloud'));

DELETE FROM schema_migrations WHERE version = '0041_notes_files_backend';
