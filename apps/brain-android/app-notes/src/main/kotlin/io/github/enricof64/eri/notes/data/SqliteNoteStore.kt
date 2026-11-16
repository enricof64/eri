package io.github.enricof64.eri.notes.data

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteException
import android.database.sqlite.SQLiteOpenHelper
import android.util.Log
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

/**
 * The notes of one profile in a SQLite database (the platform's own
 * `android.database.sqlite`), with an FTS4 index for search.
 *
 * Why not Room or SQLDelight: the repository had no persistence library
 * (ERI Chat keeps JSON files), and this store is one table, one FTS index and
 * a key/value table. The framework SQLite needs no annotation processor, no
 * Gradle plugin and no new dependency in an app that will be public; FTS4 is
 * built into every Android SQLite. The sync logic does not see SQL: it works
 * on [NoteStore], tested on the JVM with [InMemoryNoteStore].
 *
 * The file lives in `no_backup/` (a cache of the server, plus unsent edits).
 */
class SqliteNoteStore(
    context: Context,
    file: File,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : NoteStore {
    private val helper = Helper(context.applicationContext, file)
    private val lock = Mutex()
    private val _changes = MutableStateFlow(0L)
    override val changes: StateFlow<Long> = _changes.asStateFlow()

    private fun bump() { _changes.value = _changes.value + 1 }

    private suspend fun <T> read(block: (SQLiteDatabase) -> T): T = withContext(io) { block(helper.readableDatabase) }

    override suspend fun get(localId: String): LocalNote? = read { db ->
        db.query("notes", null, "local_id = ?", arrayOf(localId), null, null, null).use { it.firstNote() }
    }

    override suspend fun byRemoteId(remoteId: Long): LocalNote? = read { db ->
        db.query("notes", null, "remote_id = ?", arrayOf(remoteId.toString()), null, null, null).use { it.firstNote() }
    }

    override suspend fun list(query: NoteQuery): List<LocalNote> = read { db ->
        val where = StringBuilder("n.deleted = 0")
        val args = ArrayList<String>()
        if (query.favoritesOnly) where.append(" AND n.favorite = 1")
        query.folder?.let { f ->
            if (f.isEmpty()) where.append(" AND n.category = ''")
            else { where.append(" AND (n.category = ? OR n.category LIKE ? ESCAPE '\\')"); args += f; args += likePrefix(f) + "/%" }
        }
        val match = ftsQuery(query.text)
        val sql = if (match != null) {
            args.add(0, match)
            "SELECT n.* FROM notes n JOIN notes_fts f ON f.docid = n.rowid WHERE notes_fts MATCH ? AND $where ORDER BY n.modified DESC, n.local_id"
        } else {
            "SELECT n.* FROM notes n WHERE $where ORDER BY n.modified DESC, n.local_id"
        }
        db.rawQuery(sql, args.toTypedArray()).use { it.allNotes() }
    }

    override suspend fun dirty(): List<LocalNote> = read { db ->
        db.query("notes", null, "dirty = 1", null, null, null, "modified ASC").use { it.allNotes() }
    }

    override suspend fun synced(): List<LocalNote> = read { db ->
        db.query("notes", null, "remote_id IS NOT NULL", null, null, null, null).use { it.allNotes() }
    }

    override suspend fun folders(): List<Folder> = read { db ->
        val notes = db.rawQuery("SELECT category, COUNT(*) FROM notes WHERE deleted = 0 AND category != '' GROUP BY category", null).use { c ->
            buildList { while (c.moveToNext()) repeat(c.getInt(1)) { add(c.getString(0)) } }
        }
        foldersOf(notes.map { LocalNote(localId = "", title = "", content = "", category = it, modified = 0) })
    }

    override suspend fun insert(note: LocalNote) {
        withContext(io) { lock.withLock { helper.writableDatabase.insertOrThrow("notes", null, note.values()) } }
        bump()
    }

    override suspend fun update(localId: String, change: (LocalNote) -> LocalNote?): LocalNote? {
        val out = withContext(io) {
            lock.withLock {
                val db = helper.writableDatabase
                db.beginTransaction()
                try {
                    val cur = db.query("notes", null, "local_id = ?", arrayOf(localId), null, null, null).use { it.firstNote() }
                        ?: return@withLock null
                    val next = change(cur)?.copy(localId = localId) ?: return@withLock cur
                    // UPDATE, never REPLACE: REPLACE deletes the row without firing the
                    // delete trigger, which would leave a stale entry in the FTS index.
                    db.update("notes", next.values(), "local_id = ?", arrayOf(localId))
                    db.setTransactionSuccessful()
                    next
                } finally {
                    db.endTransaction()
                }
            }
        }
        bump()
        return out
    }

    override suspend fun purge(localId: String) {
        withContext(io) { lock.withLock { helper.writableDatabase.delete("notes", "local_id = ?", arrayOf(localId)) } }
        bump()
    }

    override suspend fun meta(key: String): String? = read { db ->
        db.query("meta", arrayOf("value"), "key = ?", arrayOf(key), null, null, null).use { c -> if (c.moveToFirst()) c.getString(0) else null }
    }

    override suspend fun setMeta(key: String, value: String?) {
        withContext(io) {
            lock.withLock {
                val db = helper.writableDatabase
                if (value == null) db.delete("meta", "key = ?", arrayOf(key))
                else db.insertWithOnConflict("meta", null, ContentValues().apply { put("key", key); put("value", value) }, SQLiteDatabase.CONFLICT_REPLACE)
            }
        }
    }

    fun close() = helper.close()

    private class Helper(context: Context, file: File) : SQLiteOpenHelper(context, file.also { it.parentFile?.mkdirs() }.absolutePath, null, VERSION) {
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
            addSyncHashes(db)
            db.execSQL("CREATE INDEX notes_modified ON notes(deleted, modified)")
            db.execSQL("CREATE INDEX notes_dirty ON notes(dirty)")
            // External-content FTS4 kept in step by triggers. unicode61 folds case and
            // accents ("citta" finds "città"); the plain tokenizer is the fallback.
            try {
                db.execSQL("CREATE VIRTUAL TABLE notes_fts USING fts4(content=\"notes\", title, body, tokenize=unicode61 \"remove_diacritics=1\")")
            } catch (e: SQLiteException) {
                Log.w(TAG, "unicode61 not available, plain FTS tokenizer: ${e.message}")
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

    companion object {
        private const val TAG = "NotesStore"
        const val VERSION = 2

        /** `"word*"` for every word (the star INSIDE the quotes: FTS4 ignores `"word"*`) (AND, prefix match), or null for no text search. */
        fun ftsQuery(text: String): String? {
            val words = text.split(Regex("\\s+"))
                .map { w -> w.filter { it.isLetterOrDigit() || it == '_' || it == '-' || it == '\'' }.replace("'", " ").trim() }
                .filter { it.isNotEmpty() }
            if (words.isEmpty()) return null
            return words.joinToString(" ") { "\"" + it.replace("\"", "") + "*\"" }
        }

        private fun likePrefix(s: String) = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    }
}

private fun LocalNote.values() = ContentValues().apply {
    put("local_id", localId)
    if (remoteId != null) put("remote_id", remoteId) else putNull("remote_id")
    put("etag", etag)
    put("title", title)
    put("body", content)
    put("category", category)
    put("favorite", if (favorite) 1 else 0)
    put("modified", modified)
    put("readonly", if (readonly) 1 else 0)
    put("dirty", if (dirty) 1 else 0)
    put("deleted", if (deleted) 1 else 0)
    put("conflict", if (conflict) 1 else 0)
    put("rev", rev)
    put("synced_hash", syncedHash)
    put("sent_hashes", sentHashes.joinToString(" "))
}

private fun Cursor.note(): LocalNote {
    fun i(n: String) = getColumnIndexOrThrow(n)
    return LocalNote(
        localId = getString(i("local_id")),
        remoteId = if (isNull(i("remote_id"))) null else getLong(i("remote_id")),
        etag = if (isNull(i("etag"))) null else getString(i("etag")),
        title = getString(i("title")),
        content = getString(i("body")),
        category = getString(i("category")),
        favorite = getInt(i("favorite")) != 0,
        modified = getLong(i("modified")),
        readonly = getInt(i("readonly")) != 0,
        dirty = getInt(i("dirty")) != 0,
        deleted = getInt(i("deleted")) != 0,
        conflict = getInt(i("conflict")) != 0,
        rev = getLong(i("rev")),
        syncedHash = if (isNull(i("synced_hash"))) null else getString(i("synced_hash")),
        sentHashes = getString(i("sent_hashes")).split(' ').filter { it.isNotEmpty() },
    )
}

private fun Cursor.firstNote(): LocalNote? = if (moveToFirst()) note() else null

private fun Cursor.allNotes(): List<LocalNote> = buildList { while (moveToNext()) add(note()) }
