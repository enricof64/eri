// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import androidx.sqlite.SQLiteConnection

/**
 * FROZEN copies of what the released Android apps wrote (SqliteNoteStore / SqliteTaskStore /
 * MessaggiDatabase `SQLiteOpenHelper`s as of origin/main before SPEC §210). Never edit these to
 * follow a schema change: they are the "installed database" the new code must keep opening.
 * The fixtures run the SQL through a raw connection, NOT through [openIosSqlDb] or the schemas,
 * so the test cannot agree with itself by construction.
 */
object Legacy {
    private const val NOTES_V1 = """CREATE TABLE notes (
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
                    rev INTEGER NOT NULL DEFAULT 0)"""

    private fun SQLiteConnection.notesTail() {
        exec("CREATE INDEX notes_modified ON notes(deleted, modified)")
        exec("CREATE INDEX notes_dirty ON notes(dirty)")
        exec("CREATE VIRTUAL TABLE notes_fts USING fts4(content=\"notes\", title, body, tokenize=unicode61 \"remove_diacritics=1\")")
        exec("CREATE TRIGGER notes_bu BEFORE UPDATE ON notes BEGIN DELETE FROM notes_fts WHERE docid = old.rowid; END")
        exec("CREATE TRIGGER notes_bd BEFORE DELETE ON notes BEGIN DELETE FROM notes_fts WHERE docid = old.rowid; END")
        exec("CREATE TRIGGER notes_au AFTER UPDATE ON notes BEGIN INSERT INTO notes_fts(docid, title, body) VALUES (new.rowid, new.title, new.body); END")
        exec("CREATE TRIGGER notes_ai AFTER INSERT ON notes BEGIN INSERT INTO notes_fts(docid, title, body) VALUES (new.rowid, new.title, new.body); END")
        exec("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
    }

    /** A notes database as the app wrote it at `user_version` 1 (no sync-hash columns), in WAL mode. */
    fun notesV1(path: String, rows: SQLiteConnection.() -> Unit) {
        val c = rawConnection(path)
        c.exec("PRAGMA journal_mode=WAL").let { }
        c.exec(NOTES_V1)
        c.notesTail()
        c.rows()
        c.setUserVersion(1)
        c.close()
    }

    /** A notes database at `user_version` 2 (current release). */
    fun notesV2(path: String, rows: SQLiteConnection.() -> Unit) {
        val c = rawConnection(path)
        c.exec("PRAGMA journal_mode=WAL").let { }
        c.exec(NOTES_V1)
        c.exec("ALTER TABLE notes ADD COLUMN synced_hash TEXT")
        c.exec("ALTER TABLE notes ADD COLUMN sent_hashes TEXT NOT NULL DEFAULT ''")
        c.notesTail()
        c.rows()
        c.setUserVersion(2)
        c.close()
    }

    fun tasksV1(path: String, rows: SQLiteConnection.() -> Unit) {
        val c = rawConnection(path)
        c.exec("CREATE TABLE tasks (local_id TEXT PRIMARY KEY, json TEXT NOT NULL)")
        c.exec("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        c.rows()
        c.setUserVersion(1)
        c.close()
    }

    /** The Messaggi cache at [version] (the tables never changed shape; bumps only forced a wipe). */
    fun messaggi(path: String, version: Int, rows: SQLiteConnection.() -> Unit) {
        val c = rawConnection(path)
        c.exec("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        c.exec("CREATE TABLE room (room_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)")
        c.exec(
            "CREATE TABLE message (room_id TEXT NOT NULL, event_id TEXT NOT NULL, ts INTEGER NOT NULL, " +
                "json TEXT NOT NULL, PRIMARY KEY (room_id, event_id))",
        )
        c.exec("CREATE INDEX message_room_ts ON message(room_id, ts)")
        c.rows()
        c.setUserVersion(version)
        c.close()
    }
}
