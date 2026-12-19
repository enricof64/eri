// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.store

/** A row of the `notes` table, field for field (the app's `LocalNote` maps to and from it). */
data class NoteRow(
    val localId: String,
    val remoteId: Long? = null,
    val etag: String? = null,
    val title: String,
    val body: String,
    val category: String = "",
    val favorite: Boolean = false,
    val modified: Long,
    val readonly: Boolean = false,
    val dirty: Boolean = false,
    val deleted: Boolean = false,
    val conflict: Boolean = false,
    val rev: Long = 0,
    val syncedHash: String? = null,
    /** `sent_hashes`: space-separated in the file, a list here. */
    val sentHashes: List<String> = emptyList(),
)

/**
 * The notes database: every SQL statement of ERI Note, in common code (same on Android and iOS).
 * Blocking and without locks of its own: the store that wraps it serialises writes (a `Mutex`) and
 * decides the thread. Opened with [openAndroidSqlDb] / [openIosSqlDb] and [NotesSchema].
 *
 * Why plain SQL and not Room or SQLDelight: one table, one FTS4 index, a key/value table, and the
 * Android apps are installed with real data — file name, SQL, indexes, triggers and `user_version`
 * migrations stay byte-for-byte what they were (SPEC §210).
 */
class NotesDb(private val db: SqlDb) {
    fun get(localId: String): NoteRow? =
        db.query("SELECT * FROM notes WHERE local_id = ?", listOf(localId)) { it.note() }.firstOrNull()

    fun byRemoteId(remoteId: Long): NoteRow? =
        db.query("SELECT * FROM notes WHERE remote_id = ?", listOf(remoteId.toString())) { it.note() }.firstOrNull()

    /**
     * Visible notes (no tombstones), most recently modified first. [text] is the user's search box
     * (FTS prefix match on every word, see [ftsQuery]); [folder] null = every folder, "" = no folder,
     * "A" = A and its sub-folders.
     */
    fun list(text: String = "", folder: String? = null, favoritesOnly: Boolean = false): List<NoteRow> {
        val where = StringBuilder("n.deleted = 0")
        val args = ArrayList<String>()
        if (favoritesOnly) where.append(" AND n.favorite = 1")
        folder?.let { f ->
            if (f.isEmpty()) where.append(" AND n.category = ''")
            else { where.append(" AND (n.category = ? OR n.category LIKE ? ESCAPE '\\')"); args += f; args += likePrefix(f) + "/%" }
        }
        val match = ftsQuery(text)
        val sql = if (match != null) {
            args.add(0, match)
            "SELECT n.* FROM notes n JOIN notes_fts f ON f.docid = n.rowid WHERE notes_fts MATCH ? AND $where ORDER BY n.modified DESC, n.local_id"
        } else {
            "SELECT n.* FROM notes n WHERE $where ORDER BY n.modified DESC, n.local_id"
        }
        return db.query(sql, args) { it.note() }
    }

    /** Notes to push (dirty, tombstones included), oldest change first. */
    fun dirty(): List<NoteRow> = db.query("SELECT * FROM notes WHERE dirty = 1 ORDER BY modified ASC") { it.note() }

    /** How many visible notes are unresolved conflict copies (a `COUNT`: no note body is read). */
    fun conflictCount(): Int =
        db.query("SELECT COUNT(*) AS n FROM notes WHERE conflict = 1 AND deleted = 0") { it.int("n") }.single()

    /** Every note the server knows (remote id set), tombstones included. */
    fun synced(): List<NoteRow> = db.query("SELECT * FROM notes WHERE remote_id IS NOT NULL") { it.note() }

    /** `(category, how many visible notes)` for every non-empty category. */
    fun categoryCounts(): List<Pair<String, Int>> =
        db.query("SELECT category, COUNT(*) AS n FROM notes WHERE deleted = 0 AND category != '' GROUP BY category") { it.string("category") to it.int("n") }

    /** Plain INSERT (a duplicate local or remote id throws). Never REPLACE: see [update]. */
    fun insert(row: NoteRow) = db.execute(INSERT, *row.args())

    /**
     * Read-modify-write in one transaction; null from [change] leaves the row as it is. Returns the
     * new row (the current one when unchanged), null when [localId] does not exist. It is an UPDATE,
     * never a REPLACE: REPLACE deletes the row without firing the delete trigger, which would leave
     * a stale entry in the FTS index.
     */
    fun update(localId: String, change: (NoteRow) -> NoteRow?): NoteRow? = db.transaction {
        val cur = get(localId) ?: return@transaction null
        val next = change(cur)?.copy(localId = localId) ?: return@transaction cur
        db.execute(UPDATE, *next.args(), localId)
        next
    }

    fun purge(localId: String) = db.execute("DELETE FROM notes WHERE local_id = ?", localId)

    fun meta(key: String): String? =
        db.query("SELECT value FROM meta WHERE key = ?", listOf(key)) { it.stringOrNull("value") }.firstOrNull()

    fun setMeta(key: String, value: String?) {
        if (value == null) db.execute("DELETE FROM meta WHERE key = ?", key)
        else db.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", key, value)
    }

    fun close() = db.close()

    companion object {
        /** `"word*"` for every word (the star INSIDE the quotes: FTS4 ignores `"word"*`) (AND, prefix match), or null for no text search. */
        fun ftsQuery(text: String): String? {
            val words = text.split(Regex("\\s+"))
                .map { w -> w.filter { it.isLetterOrDigit() || it == '_' || it == '-' || it == '\'' }.replace("'", " ").trim() }
                .filter { it.isNotEmpty() }
            if (words.isEmpty()) return null
            return words.joinToString(" ") { "\"" + it.replace("\"", "") + "*\"" }
        }

        private fun likePrefix(s: String) = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

        private const val COLUMNS = "local_id, remote_id, etag, title, body, category, favorite, modified, readonly, " +
            "dirty, deleted, conflict, rev, synced_hash, sent_hashes"
        private const val INSERT = "INSERT INTO notes ($COLUMNS) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        private const val UPDATE = "UPDATE notes SET local_id = ?, remote_id = ?, etag = ?, title = ?, body = ?, " +
            "category = ?, favorite = ?, modified = ?, readonly = ?, dirty = ?, deleted = ?, conflict = ?, rev = ?, " +
            "synced_hash = ?, sent_hashes = ? WHERE local_id = ?"
    }
}

/** The values in `COLUMNS` order. */
private fun NoteRow.args(): Array<Any?> = arrayOf(
    localId, remoteId, etag, title, body, category,
    if (favorite) 1 else 0, modified, if (readonly) 1 else 0, if (dirty) 1 else 0,
    if (deleted) 1 else 0, if (conflict) 1 else 0, rev, syncedHash, sentHashes.joinToString(" "),
)

private fun SqlRow.note(): NoteRow = NoteRow(
    localId = string("local_id"),
    remoteId = longOrNull("remote_id"),
    etag = stringOrNull("etag"),
    title = string("title"),
    body = string("body"),
    category = string("category"),
    favorite = int("favorite") != 0,
    modified = long("modified"),
    readonly = int("readonly") != 0,
    dirty = int("dirty") != 0,
    deleted = int("deleted") != 0,
    conflict = int("conflict") != 0,
    rev = long("rev"),
    syncedHash = stringOrNull("synced_hash"),
    sentHashes = string("sent_hashes").split(' ').filter { it.isNotEmpty() },
)
