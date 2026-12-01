// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.NotesConflictException
import io.github.enricof64.eri.shared.notes.NoteList
import io.github.enricof64.eri.shared.notes.NoteWrite
import io.github.enricof64.eri.shared.notes.RemoteNote
import kotlinx.coroutines.yield

/**
 * The server side of SPEC §24 in memory, with Nextcloud Notes' semantics:
 * per-note etags, `prune_before` (unchanged notes come as `{id}`), a list etag
 * (null = 304), `If-Match` → 412 with the current note. Fictional content.
 */
class FakeNotesServer(var clock: Long = 1_000_000) : NotesRemote {
    val notes = LinkedHashMap<Long, RemoteNote>()
    private var nextId = 1L
    private var etagSeq = 0
    var offline = false
    /** Thrown by every call when set (e.g. 503 `notes.not_configured`). */
    var failure: BrainApiException? = null
    val calls = mutableListOf<String>()
    /** Runs inside [update] before answering (to simulate typing while a push is in flight). */
    var duringUpdate: (suspend () -> Unit)? = null
    /** The next create/update IS applied, then its answer is lost with this error (timeout, connection dropped). */
    var loseNextAnswer: BrainApiException? = null
    /** The next create fails with this error WITHOUT being applied. */
    var failNextCreate: BrainApiException? = null

    /** The answer travels back (a suspension point: a cancelled caller notices here), or is lost. */
    private suspend fun answerLost() {
        loseNextAnswer?.let { loseNextAnswer = null; throw it }
        yield()
    }

    private fun etag() = "e${++etagSeq}"

    private fun check(call: String) {
        calls += call
        if (offline) throw BrainApiException(0, "network", "unreachable")
        failure?.let { throw it }
    }

    /** A note made on another device. */
    fun add(title: String, content: String, category: String = "", favorite: Boolean = false): RemoteNote {
        val n = RemoteNote(nextId++, etag(), false, title, category, content, favorite, clock)
        notes[n.id] = n
        return n
    }

    /** An edit made on another device. */
    fun editElsewhere(id: Long, content: String, title: String? = null): RemoteNote {
        clock += 10
        val n = notes.getValue(id).copy(content = content, title = title ?: notes.getValue(id).title, etag = etag(), modified = clock)
        notes[id] = n
        return n
    }

    fun deleteElsewhere(id: Long) {
        clock += 10
        notes.remove(id)
    }

    private fun listEtag() = "\"" + notes.values.joinToString(",") { "${it.id}:${it.etag}" }.hashCode() + "\""

    override suspend fun list(pruneBefore: Long?, ifNoneMatch: String?): NoteList? {
        check("list prune=$pruneBefore etag=${ifNoneMatch != null}")
        val e = listEtag()
        if (ifNoneMatch == e) return null
        val items = notes.values.map { n ->
            if (pruneBefore != null && (n.modified ?: 0) < pruneBefore) RemoteNote(n.id) else n
        }
        return NoteList(items, lastModified = clock, etag = e)
    }

    override suspend fun get(id: Long): RemoteNote {
        check("get $id")
        return notes[id] ?: throw BrainApiException(404, "notes.not_found", "note not found")
    }

    override suspend fun create(note: NoteWrite): RemoteNote {
        check("create ${note.title}")
        failNextCreate?.let { failNextCreate = null; throw it }
        clock += 1
        val n = RemoteNote(nextId++, etag(), false, note.title, note.category.orEmpty(), note.content, note.favorite ?: false, clock)
        notes[n.id] = n
        answerLost()
        return n
    }

    override suspend fun update(id: Long, note: NoteWrite, ifMatch: String?): RemoteNote {
        check("update $id if=$ifMatch")
        duringUpdate?.invoke()
        val cur = notes[id] ?: throw BrainApiException(404, "notes.not_found", "note not found")
        if (ifMatch != null && ifMatch != cur.etag) throw NotesConflictException(cur)
        clock += 1
        val n = cur.copy(content = note.content, title = note.title ?: cur.title, category = note.category ?: cur.category,
            favorite = note.favorite ?: cur.favorite, etag = etag(), modified = clock)
        notes[id] = n
        answerLost()
        return n
    }

    override suspend fun delete(id: Long) {
        check("delete $id")
        val n = notes.remove(id) ?: throw BrainApiException(404, "notes.not_found", "note not found")
        trashed["${n.title}.md.d$clock"] = n
    }

    /** Nextcloud's trash bin (SPEC §74.5): entry name → the note as it was (same id, same modified). */
    val trashed = LinkedHashMap<String, RemoteNote>()

    override suspend fun trash(): io.github.enricof64.eri.shared.notes.NotesTrash {
        check("trash")
        return io.github.enricof64.eri.shared.notes.NotesTrash(items = trashed.map { (k, n) ->
            io.github.enricof64.eri.shared.notes.TrashedNote(k, n.title.orEmpty(), n.category.orEmpty(), clock.toDouble(), clock + 30 * 86400.0)
        })
    }

    override suspend fun restoreFromTrash(item: String) {
        check("restore $item")
        val n = trashed.remove(item) ?: throw BrainApiException(404, "notes.not_found", "not in the trash")
        notes[n.id] = n
    }

    override suspend fun purgeFromTrash(item: String) {
        check("purge $item")
        trashed.remove(item) ?: throw BrainApiException(404, "notes.not_found", "not in the trash")
    }

    override suspend fun emptyTrash() { check("empty"); trashed.clear() }
}
