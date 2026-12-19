// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.data

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * A note on the phone. The local database is the source of truth for the UI:
 * every edit lands here first ([dirty]) and the sync engine reconciles it with
 * the server later.
 */
data class LocalNote(
    /** Stable on the phone (a UUID), also before the server knows the note. */
    val localId: String,
    /** The server's id; null until the note has been created there. */
    val remoteId: Long? = null,
    /** The server version this note was last in sync with (`If-Match` of the next push). */
    val etag: String? = null,
    val title: String,
    val content: String,
    /** Folder path, `/`-separated; empty = no folder. */
    val category: String = "",
    val favorite: Boolean = false,
    /** Last change, seconds since the epoch (local edit or server version). */
    val modified: Long,
    val readonly: Boolean = false,
    /** Changed on the phone, not on the server yet. */
    val dirty: Boolean = false,
    /** Deleted on the phone: kept as a tombstone until the server delete succeeds. */
    val deleted: Boolean = false,
    /** A copy made by a sync conflict (the phone's text): shown with a badge until resolved. */
    val conflict: Boolean = false,
    /** Local edit counter: a push only marks the note clean if nobody typed meanwhile. */
    val rev: Long = 0,
    /** [ContentHash] of the server's text at [etag]: a 412 whose text is still this one is not a conflict. */
    val syncedHash: String? = null,
    /**
     * [ContentHash]es of writes sent since the last confirmed one whose answer never
     * came back (timeout, cancelled, connection dropped): the server may hold any of
     * them. A 412 showing one of these is the phone's own write, not someone else's;
     * with [remoteId] null it is a create in doubt, looked for on the server before
     * creating again (a POST is not idempotent).
     */
    val sentHashes: List<String> = emptyList(),
)

/** What the list shows. */
data class NoteQuery(
    val text: String = "",
    /** null = every folder; "" = notes without folder; "A" = A and its sub-folders. */
    val folder: String? = null,
    val favoritesOnly: Boolean = false,
)

data class Folder(val path: String, val count: Int)

/**
 * The phone's notes, one store per profile. Every write goes through [insert],
 * [update] or [purge] and bumps [changes], which the UI and the editor observe.
 * [update] is atomic (read-modify-write under the store's lock): the editor and
 * the sync engine can both write the same note without losing either change.
 */
interface NoteStore {
    val changes: StateFlow<Long>

    suspend fun get(localId: String): LocalNote?
    suspend fun byRemoteId(remoteId: Long): LocalNote?

    /** Visible notes (no tombstones) matching [query], most recently modified first. */
    suspend fun list(query: NoteQuery = NoteQuery()): List<LocalNote>

    /** Notes to push (dirty, tombstones included), oldest change first. */
    suspend fun dirty(): List<LocalNote>

    /** Every note the server knows (remoteId set), tombstones included. */
    suspend fun synced(): List<LocalNote>

    /** How many visible notes are unresolved conflict copies, without loading any text. */
    suspend fun conflictCount(): Int

    suspend fun folders(): List<Folder>

    suspend fun insert(note: LocalNote)

    /** Applies [change] to the current row; null from [change] leaves it as it is. Returns the new row. */
    suspend fun update(localId: String, change: (LocalNote) -> LocalNote?): LocalNote?

    suspend fun purge(localId: String)

    suspend fun meta(key: String): String?
    suspend fun setMeta(key: String, value: String?)
}

/** Shared by both stores: does [n] match [q]? (the SQLite store does the text part with FTS). */
internal fun NoteQuery.matchesFolder(n: LocalNote): Boolean {
    if (favoritesOnly && !n.favorite) return false
    val f = folder ?: return true
    return if (f.isEmpty()) n.category.isEmpty() else n.category == f || n.category.startsWith("$f/")
}

/** Folders in use, with their parents (a note in A/B also makes A a folder). Counts are notes directly or below. */
internal fun foldersOf(notes: List<LocalNote>): List<Folder> {
    val counts = HashMap<String, Int>()
    for (n in notes) {
        val segs = n.category.split('/').filter { it.isNotBlank() }
        for (i in segs.indices) {
            val p = segs.subList(0, i + 1).joinToString("/")
            counts[p] = (counts[p] ?: 0) + 1
        }
    }
    return counts.entries.sortedWith(compareBy({ it.key.lowercase() }, { it.key })).map { Folder(it.key, it.value) }
}

/** For tests and previews: the same semantics as the SQLite store, with a plain substring search. */
class InMemoryNoteStore : NoteStore {
    private val lock = Mutex()
    private val rows = LinkedHashMap<String, LocalNote>()
    private val metas = HashMap<String, String>()
    private val _changes = MutableStateFlow(0L)
    override val changes: StateFlow<Long> = _changes.asStateFlow()

    val all: List<LocalNote> get() = rows.values.toList()

    private fun bump() { _changes.value = _changes.value + 1 }

    override suspend fun get(localId: String) = lock.withLock { rows[localId] }
    override suspend fun byRemoteId(remoteId: Long) = lock.withLock { rows.values.firstOrNull { it.remoteId == remoteId } }

    override suspend fun list(query: NoteQuery): List<LocalNote> = lock.withLock {
        val words = query.text.lowercase().split(Regex("\\s+")).filter { it.isNotBlank() }
        rows.values.filter { !it.deleted && query.matchesFolder(it) }
            .filter { n -> words.all { w -> n.title.lowercase().contains(w) || n.content.lowercase().contains(w) } }
            .sortedWith(compareByDescending<LocalNote> { it.modified }.thenBy { it.localId })
    }

    override suspend fun dirty() = lock.withLock { rows.values.filter { it.dirty }.sortedBy { it.modified } }
    override suspend fun conflictCount() = lock.withLock { rows.values.count { it.conflict && !it.deleted } }
    override suspend fun synced() = lock.withLock { rows.values.filter { it.remoteId != null } }
    override suspend fun folders() = lock.withLock { foldersOf(rows.values.filter { !it.deleted }) }

    override suspend fun insert(note: LocalNote) {
        lock.withLock { rows[note.localId] = note }
        bump()
    }

    override suspend fun update(localId: String, change: (LocalNote) -> LocalNote?): LocalNote? {
        val out = lock.withLock {
            val cur = rows[localId] ?: return@withLock null
            val next = change(cur) ?: return@withLock cur
            rows[localId] = next.copy(localId = localId)
            rows[localId]
        }
        bump()
        return out
    }

    override suspend fun purge(localId: String) {
        lock.withLock { rows.remove(localId) }
        bump()
    }

    override suspend fun meta(key: String) = lock.withLock { metas[key] }
    override suspend fun setMeta(key: String, value: String?) {
        lock.withLock { if (value == null) metas.remove(key) else metas[key] = value }
    }
}
