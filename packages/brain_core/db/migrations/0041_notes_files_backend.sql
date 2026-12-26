-- 0041_notes_files_backend.sql
--
-- ERI Note on ERI Files (SPEC 1001, slice N1): a person's notes can be plain Markdown files in their
-- Files space `notes`. The record of which store a person is on (`brain_notes_backend`, 0014) may now say `files`.
--
-- * ONE CONSTRAINT, no data touched. The CHECK of 0014 allowed `internal` and `nextcloud`; this widens it. Nobody is
--   moved by this migration: a person is recorded on `files` only by `python -m assist.notes_migrate --to files --apply`.
-- * IDEMPOTENT: the old constraint is dropped if there, the new one is added under the same name.
-- * REVERSIBLE while nobody is on `files`: ../rollback/0041_notes_files_backend.sql refuses otherwise.

ALTER TABLE brain_notes_backend DROP CONSTRAINT IF EXISTS brain_notes_backend_backend_check;
ALTER TABLE brain_notes_backend
    ADD CONSTRAINT brain_notes_backend_backend_check CHECK (backend IN ('internal', 'nextcloud', 'files'));
