// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.store

import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteException
import android.database.sqlite.SQLiteOpenHelper
import java.io.File

/*
 * FROZEN copies of the `SQLiteOpenHelper`s the released apps shipped (origin/main before SPEC §210):
 * the databases written through them are the "installed ones" the new code must keep opening.
 * Never edit the SQL to follow a schema change. Only the class names and the `version` parameter
 * (to also write the older Notes v1 and Messaggi v4 layouts) differ from the originals.
 */

class LegacyNotesHelper(context: Context, file: File, private val version: Int) : SQLiteOpenHelper(context, file.also { it.parentFile?.mkdirs() }.absolutePath, null, version) {
    override fun onConfigure(db: SQLiteDatabase) {
        db.enableWriteAheadLogging()
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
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
        if (version >= 2) addSyncHashes(db)   // frozen v1 = the same onCreate before the hash columns existed
        db.execSQL("CREATE INDEX notes_modified ON notes(deleted, modified)")
        db.execSQL("CREATE INDEX notes_dirty ON notes(dirty)")
        // External-content FTS4 kept in step by triggers. unicode61 folds case and
        // accents ("citta" finds "città"); the plain tokenizer is the fallback.
        try {
            db.execSQL("CREATE VIRTUAL TABLE notes_fts USING fts4(content=\"notes\", title, body, tokenize=unicode61 \"remove_diacritics=1\")")
        } catch (e: SQLiteException) {
            println("legacy: unicode61 not available, plain FTS tokenizer: ${e.message}")
            db.execSQL("CREATE VIRTUAL TABLE notes_fts USING fts4(content=\"notes\", title, body)")
        }
        db.execSQL("CREATE TRIGGER notes_bu BEFORE UPDATE ON notes BEGIN DELETE FROM notes_fts WHERE docid = old.rowid; END")
        db.execSQL("CREATE TRIGGER notes_bd BEFORE DELETE ON notes BEGIN DELETE FROM notes_fts WHERE docid = old.rowid; END")
        db.execSQL("CREATE TRIGGER notes_au AFTER UPDATE ON notes BEGIN INSERT INTO notes_fts(docid, title, body) VALUES (new.rowid, new.title, new.body); END")
        db.execSQL("CREATE TRIGGER notes_ai AFTER INSERT ON notes BEGIN INSERT INTO notes_fts(docid, title, body) VALUES (new.rowid, new.title, new.body); END")
        db.execSQL("CREATE TABLE meta (key TEXT PRIMARY KEY NOT NULL, value TEXT)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        if (oldVersion < 2) addSyncHashes(db)
    }

    /** v2: what the sync remembers of the server's text and of writes in doubt (see [LocalNote.sentHashes]). */
    private fun addSyncHashes(db: SQLiteDatabase) {
        db.execSQL("ALTER TABLE notes ADD COLUMN synced_hash TEXT")
        db.execSQL("ALTER TABLE notes ADD COLUMN sent_hashes TEXT NOT NULL DEFAULT ''")
    }
}

class LegacyTasksHelper(context: Context, file: File) : SQLiteOpenHelper(context, file.also { it.parentFile?.mkdirs() }.path, null, 1) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE tasks (local_id TEXT PRIMARY KEY, json TEXT NOT NULL)")
        db.execSQL("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit
}

class LegacyMessaggiHelper(context: Context, version: Int) : SQLiteOpenHelper(context, "messaggi.db", null, version) {
    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        db.execSQL("CREATE TABLE room (room_id TEXT PRIMARY KEY, state_json TEXT NOT NULL)")
        db.execSQL(
            "CREATE TABLE message (room_id TEXT NOT NULL, event_id TEXT NOT NULL, ts INTEGER NOT NULL, " +
                "json TEXT NOT NULL, PRIMARY KEY (room_id, event_id))",
        )
        db.execSQL("CREATE INDEX message_room_ts ON message(room_id, ts)")
    }

    // The cache is disposable: it is always rebuilt from a full `/sync` whenever it's missing or
    // belongs to a different account (see MessaggiLocalStore.load's doc) — a future schema change
    // just drops everything and starts over, never a real migration.
    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        db.execSQL("DROP TABLE IF EXISTS meta")
        db.execSQL("DROP TABLE IF EXISTS room")
        db.execSQL("DROP TABLE IF EXISTS message")
        onCreate(db)
    }
}
