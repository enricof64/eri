-- 0014_notes.sql
--
-- ERI Note's own store (SPEC §243): notes for a person who has no Nextcloud.
--
-- What it does, and why it is safe on a live database:
--
-- * NEW TABLES ONLY. No ALTER of an existing table, no backfill: nothing takes a
--   lock on a table an older image uses, and older images never read these.
-- * IDEMPOTENT. IF NOT EXISTS everywhere; a second run is a no-op.
-- * NOTHING USES IT until a person without Nextcloud opens ERI Note: the routes
--   (/v1/internal/notes, service credential only) are reached by brain-assist,
--   which keeps using Nextcloud for whoever has a connector.
-- * REVERSIBLE. ../rollback/0014_notes.sql drops exactly these tables.
--
-- Times are epoch seconds (bigint): that is what the apps and the Notes API
-- speak. `updated` is the server clock of the last change, `modified` the one
-- the client reports.

CREATE TABLE IF NOT EXISTS brain_notes (
    id           bigserial PRIMARY KEY,
    owner        text   NOT NULL,
    title        text   NOT NULL,
    content      text   NOT NULL DEFAULT '',
    category     text   NOT NULL DEFAULT '',
    favorite     boolean NOT NULL DEFAULT false,
    modified     bigint NOT NULL,
    updated      bigint NOT NULL,
    rev          bigint NOT NULL DEFAULT 1,
    etag         text   NOT NULL,
    deleted_at   bigint,                 -- in the trash since (NULL = live)
    archived_at  bigint,                 -- migrated to Nextcloud: kept, never listed
    migrated_to  text,                   -- its id on the Nextcloud side
    source_ref   text,                   -- 'nextcloud:<id>' when imported from there
    import_rev   bigint                  -- the `rev` the import finished at (NULL = not finished)
);

CREATE INDEX IF NOT EXISTS brain_notes_owner_idx ON brain_notes (owner, id);
CREATE UNIQUE INDEX IF NOT EXISTS brain_notes_source_idx
    ON brain_notes (owner, source_ref) WHERE source_ref IS NOT NULL;

-- Images, drawings (PNG + `.ink.json` strokes): bytes in the database, so they
-- are in the same backups as the text and need no new volume. They live and die
-- with their note.
CREATE TABLE IF NOT EXISTS brain_note_files (
    note_id  bigint NOT NULL REFERENCES brain_notes(id) ON DELETE CASCADE,
    name     text   NOT NULL,
    mime     text   NOT NULL,
    size     integer NOT NULL,
    data     bytea  NOT NULL,
    created  bigint NOT NULL,
    PRIMARY KEY (note_id, name)
);

-- Which store holds a person's notes. Written on first use and then fixed: the
-- selector never re-derives it from the Nextcloud connector, so a connector that
-- disappears (or appears) cannot silently swap a person's notes for an empty list.
CREATE TABLE IF NOT EXISTS brain_notes_backend (
    user_id  text PRIMARY KEY,
    backend  text NOT NULL CHECK (backend IN ('internal', 'nextcloud')),
    since    bigint NOT NULL
);
