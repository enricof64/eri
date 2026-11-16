package io.github.enricof64.eri.notes.data

import android.content.Context
import io.github.enricof64.eri.store.NoteRow
import io.github.enricof64.eri.store.NotesDb
import io.github.enricof64.eri.store.NotesSchema
import io.github.enricof64.eri.store.openAndroidSqlDb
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
 * The notes of one profile in SQLite, with an FTS4 index for search. The SQL, the schema, the
 * migrations and the row mapping are [NotesDb] in `:core:store` (shared with iOS, SPEC §210); this
 * class is what stays here: the [NoteStore] contract (suspend, write lock, [changes]) and the
 * [LocalNote] mapping. The file lives in `no_backup/` (a cache of the server, plus unsent edits).
 *
 * Why not Room or SQLDelight: the repository had no persistence library (ERI Chat keeps JSON
 * files), and this store is one table, one FTS index and a key/value table. The framework SQLite
 * needs no annotation processor, no Gradle plugin and no new dependency in an app that will be
 * public; FTS4 is built into every Android SQLite. The sync logic does not see SQL: it works on
 * [NoteStore], tested on the JVM with [InMemoryNoteStore].
 */
class SqliteNoteStore(
    context: Context,
    file: File,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : NoteStore {
    private val notes = NotesDb(openAndroidSqlDb(context, file.also { it.parentFile?.mkdirs() }.absolutePath, NotesSchema))
    private val lock = Mutex()
    private val _changes = MutableStateFlow(0L)
    override val changes: StateFlow<Long> = _changes.asStateFlow()

    private fun bump() { _changes.value = _changes.value + 1 }

    private suspend fun <T> read(block: () -> T): T = withContext(io) { block() }

    override suspend fun get(localId: String): LocalNote? = read { notes.get(localId)?.toLocal() }

    override suspend fun byRemoteId(remoteId: Long): LocalNote? = read { notes.byRemoteId(remoteId)?.toLocal() }

    override suspend fun list(query: NoteQuery): List<LocalNote> = read {
        notes.list(query.text, query.folder, query.favoritesOnly).map { it.toLocal() }
    }

    override suspend fun dirty(): List<LocalNote> = read { notes.dirty().map { it.toLocal() } }

    override suspend fun synced(): List<LocalNote> = read { notes.synced().map { it.toLocal() } }

    override suspend fun folders(): List<Folder> = read {
        val all = notes.categoryCounts().flatMap { (category, n) -> List(n) { category } }
        foldersOf(all.map { LocalNote(localId = "", title = "", content = "", category = it, modified = 0) })
    }

    override suspend fun insert(note: LocalNote) {
        withContext(io) { lock.withLock { notes.insert(note.toRow()) } }
        bump()
    }

    override suspend fun update(localId: String, change: (LocalNote) -> LocalNote?): LocalNote? {
        val out = withContext(io) {
            lock.withLock { notes.update(localId) { cur -> change(cur.toLocal())?.toRow() }?.toLocal() }
        }
        bump()
        return out
    }

    override suspend fun purge(localId: String) {
        withContext(io) { lock.withLock { notes.purge(localId) } }
        bump()
    }

    override suspend fun meta(key: String): String? = read { notes.meta(key) }

    override suspend fun setMeta(key: String, value: String?) {
        withContext(io) { lock.withLock { notes.setMeta(key, value) } }
    }

    fun close() = notes.close()

    companion object {
        const val VERSION = 2

        /** `"word*"` for every word (the star INSIDE the quotes: FTS4 ignores `"word"*`) (AND, prefix match), or null for no text search. */
        fun ftsQuery(text: String): String? = NotesDb.ftsQuery(text)
    }
}

private fun LocalNote.toRow() = NoteRow(
    localId, remoteId, etag, title, content, category, favorite, modified, readonly, dirty, deleted, conflict, rev, syncedHash, sentHashes,
)

private fun NoteRow.toLocal() = LocalNote(
    localId = localId, remoteId = remoteId, etag = etag, title = title, content = body, category = category,
    favorite = favorite, modified = modified, readonly = readonly, dirty = dirty, deleted = deleted, conflict = conflict,
    rev = rev, syncedHash = syncedHash, sentHashes = sentHashes,
)
