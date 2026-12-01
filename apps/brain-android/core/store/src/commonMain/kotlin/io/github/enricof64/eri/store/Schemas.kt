// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

/**
 * The notes database. Version 1 had the `notes` table without the sync hashes; version 2 added
 * `synced_hash` and `sent_hashes`. The statements are copied from the released Android code and must
 * not change: installed files carry them. A change to the schema is a NEW version with an
 * [upgrade] step, never an edit of [create] alone.
 */
object NotesSchema : DbSchema {
    override val version = 2
    override val wal = true

    override fun create(db: SqlDb) {
        db.execute(
            """CREATE TABLE notes (
                    local_id TEXT PRIMARY KEY NOT NULL,
                    remote_id INTEGER UNIQUE,
                    etag TEXT,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    favorite INTEGER NOT NULL DEFAULT 0,
                    modified INTEGER NOT NULL,
                    readonly INTEGER NOT NULL DEFAULT 0,
                    dirty INTEGER NOT NULL DEFAULT 0,
                    deleted INTEGER NOT NULL DEFAULT 0,
                    conflict INTEGER NOT NULL DEFAULT 0,
                    rev INTEGER NOT NULL DEFAULT 0)""",
        )
        addSyncHashes(db)
        db.execute("CREATE INDEX notes_modified ON notes(deleted, modified)")
        db.execute("CREATE INDEX notes_dirty ON notes(dirty)")
        // External-content FTS4 kept in step by triggers. unicode61 folds case and
        // accents ("citta" finds "città"); the plain tokenizer is the fallback.
        try {
            db.execute("CREATE VIRTUAL TABLE notes_fts USING fts4(content=\"notes\", title, body, tokenize=unicode61 \"remove_diacritics=1\")")
        } catch (e: Exception) {
            db.execute("CREATE VIRTUAL TABLE notes_fts USING fts4(content=\"notes\", title, body)")
        }
        db.execute("CREATE TRIGGER notes_bu BEFORE UPDATE ON notes BEGIN DELETE FROM notes_fts WHERE docid = old.rowid; END")
        db.execute("CREATE TRIGGER notes_bd BEFORE DELETE ON notes BEGIN DELETE FROM notes_fts WHERE docid = old.rowid; END")
        db.execute("CREATE TRIGGER notes_au AFTER UPDATE ON notes BEGIN INSERT INTO notes_fts(docid, title, body) VALUES (new.rowid, new.title, new.body); END")
        db.execute("CREATE TRIGGER notes_ai AFTER INSERT ON notes BEGIN INSERT INTO notes_fts(docid, title, body) VALUES (new.rowid, new.title, new.body); END")
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
    }

    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) addSyncHashes(db)
    }

    /** v2: what the sync remembers of the server's text and of writes in doubt (see `LocalNote.sentHashes`). */
    private fun addSyncHashes(db: SqlDb) {
        db.execute("ALTER TABLE notes ADD COLUMN synced_hash TEXT")
        db.execute("ALTER TABLE notes ADD COLUMN sent_hashes TEXT NOT NULL DEFAULT ''")
    }
}

/** The tasks database: rows are JSON blobs keyed by local id, plus a key/value table. Version 1 since the first release. */
object TasksSchema : DbSchema {
    override val version = 1

    override fun create(db: SqlDb) {
        db.execute("CREATE TABLE tasks (local_id TEXT PRIMARY KEY, json TEXT NOT NULL)")
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    }

    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) = Unit
}

/**
 * The Messaggi cache. It is disposable (rebuilt from a full Matrix `/sync` whenever it is missing or
 * belongs to a different account), so a schema change just drops everything and starts over, never a
 * real migration. History of the bumps (1 was the first release):
 *
 * Bumped to 2 (swipe-actions round): `RoomSnapshot` gained `archived`/`muted`/
 * `myPowerLevel`/`sendMessageRequiredLevel`, all derived from state/account-data events
 * Matrix only RESENDS on change (`m.tag`, `m.room.power_levels`, `m.push_rules`) — a row
 * cached under version 1 would otherwise decode with every one of those at its default
 * (never archived, never a channel, never muted) and stay wrong until that room's state
 * happened to change again, which could be never. `onUpgrade`'s own doc already says to
 * just wipe and let the next full `/sync` repopulate everything correctly — see there.
 * Bumped to 3 (swipe-right-to-mark-unread round): `RoomSnapshot` gained
 * `manuallyMarkedUnread`, same reasoning — `m.marked_unread` is only resent on change.
 * Bumped to 4 ("@" mention avatar round): `RoomSnapshot` gained `memberAvatars` — a
 * member's `m.room.member` (which carries `avatar_url`) is, per `RoomState.names`'s own
 * doc, only resent ONCE PER CONNECTION LIFETIME under `lazy_load_members`, not resent on
 * every restart — a v3 row decoded under the new model would default every member's
 * avatar to "none" and an incremental `/sync` resumed from it would likely never repeat
 * those events, leaving the mention dropdown photo-less until something else (a room
 * rejoin, a membership change) happened to resend them. Same forced-full-resync fix as the
 * two bumps above.
 * Bumped to 5 (reaction round): `RoomSnapshot` gained `reactions` — an `m.reaction` event,
 * once seen, is likewise never resent by an unchanged incremental `/sync`. Same
 * forced-full-resync fix, with the same honest limit messages themselves already have: a
 * full `/sync` only returns each room's own recent timeline window, so a reaction on a
 * message outside that window is not recovered by this bump alone — only [loadOlder]'s own
 * backfill (which this round also feeds through `RoomAccumulator.putReaction`) can reach
 * further back.
 */
object MessaggiSchema : DbSchema {
    override val version = 5

    override fun create(db: SqlDb) {
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execute("CREATE TABLE room (room_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)")
        db.execute(
            "CREATE TABLE message (room_id TEXT NOT NULL, event_id TEXT NOT NULL, ts INTEGER NOT NULL, " +
                "json TEXT NOT NULL, PRIMARY KEY (room_id, event_id))",
        )
        db.execute("CREATE INDEX message_room_ts ON message(room_id, ts)")
    }

    override fun upgrade(db: SqlDb, oldVersion: Int, newVersion: Int) {
        db.execute("DROP TABLE IF EXISTS meta")
        db.execute("DROP TABLE IF EXISTS room")
        db.execute("DROP TABLE IF EXISTS message")
        create(db)
    }
}
