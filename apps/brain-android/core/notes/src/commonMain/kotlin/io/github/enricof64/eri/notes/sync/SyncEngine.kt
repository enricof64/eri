// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.sync

import io.github.enricof64.eri.core.sync.SyncOutcome
import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.data.NoteStore
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.NotesConflictException
import io.github.enricof64.eri.shared.notes.NoteWrite
import io.github.enricof64.eri.shared.notes.RemoteNote
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/**
 * Reconciles the phone's notes with the server (SPEC §24.3). Push, pull, then
 * the creates that were in doubt:
 *
 * **Push** — every dirty note, oldest first:
 *  - new on the phone → `POST`; the server id and etag are stored;
 *  - edited → `PUT` with `If-Match: <etag it was edited from>`;
 *  - 412 (changed on the server meanwhile) → if the server's text is the one the
 *    phone last synced or one of the phone's own writes whose answer was lost
 *    ([LocalNote.sentHashes]), it is NOT a conflict: the new etag is taken and
 *    the PUT is sent again. Otherwise **both versions are kept**: the server's
 *    text replaces the note in place, the phone's text becomes a new note
 *    «<title> (conflict <date>)» flagged [LocalNote.conflict], pushed too;
 *  - 404 (deleted on the server meanwhile) → the phone's text is created again;
 *  - deleted on the phone (tombstone) → `DELETE`, unless the server copy changed
 *    after the phone last saw it: then the server's text comes back instead.
 *  A note is marked clean only if nobody typed while it was in flight ([LocalNote.rev]).
 *
 * **Pull** — `GET /v1/notes?prune_before=<last_modified>` with
 * `If-None-Match: <last list etag>`: 304 = nothing to do; otherwise changed
 * notes are written over clean local copies (a dirty copy is left alone: its
 * push will meet the 412 above), and notes missing from the list are deleted
 * on the phone — or, if they have unsent edits, re-created on the server.
 *
 * **Creates in doubt** — a `POST` is not idempotent: when its answer is lost
 * the server may have the note already. Such a note is not created again in
 * the push; the pull looks for a new server note with the same text
 * ([LocalNote.sentHashes]) and adopts it, and only if there is none is it
 * created after the pull.
 *
 * Each note's write and the bookkeeping after it run to completion even when
 * the sync is cancelled (screen closed, WorkManager replaced the job): a write
 * the server applied but the phone forgot is what used to make false conflicts.
 * A network failure stops the sync (everything stays dirty, nothing is lost);
 * any other error on one note skips that note.
 */
class SyncEngine(
    private val store: NoteStore,
    private val remote: NotesRemote,
    /** Seconds since the epoch. */
    private val clock: () -> Long,
    /** Title of the conflict copy: (original title, epoch seconds) → «Title (conflict 8 Oct 14:02)». */
    private val conflictTitle: (String, Long) -> String,
    /** Title for a note without words (the server needs one: it is a file name). */
    private val untitled: String = "Note",
    private val newId: () -> String,
) {
    data class Report(
        val pushed: Int = 0,
        val pulled: Int = 0,
        val deletedHere: Int = 0,
        val deletedThere: Int = 0,
        val conflicts: Int = 0,
        val restored: Int = 0,
        val failed: Int = 0,
        /** The server was unreachable: the sync stopped, everything is still queued. */
        override val offline: Boolean = false,
        /** A server-side error that stops every sync (e.g. `notes.not_configured`). */
        val error: BrainApiException? = null,
        /** Local ids of the conflict copies made by this sync. */
        val conflictCopies: List<String> = emptyList(),
        /** Creates in doubt found on the server instead of being created twice. */
        val adopted: Int = 0,
    ) : SyncOutcome {
        val ok: Boolean get() = !offline && error == null && failed == 0
    }

    private class Stop(val error: BrainApiException) : Exception(error)

    private val lock = Mutex()

    suspend fun sync(): Report = lock.withLock {
        val r = Counter()
        try {
            val inDoubt = push(r)
            pull(r)   // a failed list stops the sync here: the creates in doubt wait for the next one
            pushAfterPull(inDoubt, r)
            store.setMeta(META_LAST_SYNC, clock().toString())
            // a note the server refused (4xx) stays dirty: its error must stay visible, not be cleared
            store.setMeta(META_LAST_ERROR, r.refusedCode)
        } catch (s: Stop) {
            val e = s.error
            store.setMeta(META_LAST_ERROR, if (e.isNetwork) null else e.code)
            return@withLock r.report(offline = e.isNetwork, error = e.takeUnless { it.isNetwork })
        }
        r.report()
    }

    // ── push ────────────────────────────────────────────────────────────────

    /** Pushes every dirty note but the creates in doubt; returns their local ids. */
    private suspend fun push(r: Counter): List<String> {
        val inDoubt = ArrayList<String>()
        for (n in store.dirty()) {
            if (n.remoteId == null && !n.deleted && n.sentHashes.isNotEmpty()) {
                inDoubt += n.localId
                continue
            }
            guarded(r) { pushOne(n, r) }
        }
        return inDoubt
    }

    /** After the pull: the creates in doubt it did not find on the server are created now. */
    private suspend fun pushAfterPull(inDoubt: List<String>, r: Counter) {
        for (localId in inDoubt) {
            val n = store.get(localId) ?: continue
            if (!n.dirty) continue
            guarded(r) { pushOne(n, r) }
        }
    }

    /** One note's write and its bookkeeping: not interrupted by a cancellation (see the class doc). */
    private suspend fun pushOne(n: LocalNote, r: Counter) {
        currentCoroutineContext().ensureActive()
        withContext(NonCancellable) { pushOneNow(n, r) }
    }

    private suspend fun pushOneNow(n: LocalNote, r: Counter) {
        val id = n.remoteId
        when {
            n.deleted && id == null -> store.purge(n.localId)
            n.deleted && id != null -> pushDelete(n, id, r)
            n.readonly -> store.update(n.localId) { it.copy(dirty = false) }   // cannot be written: the pull restores it
            id == null -> {
                create(n)
                r.pushed++
            }
            else -> pushUpdate(n, id, r, retried = false)
        }
    }

    /** `POST`, remembering what was sent first: if the answer is lost, the next sync looks for it. */
    private suspend fun create(n: LocalNote) {
        val sent = sending(n)
        settle(sent, remote.create(write(sent)))
    }

    private suspend fun pushUpdate(n: LocalNote, id: Long, r: Counter, retried: Boolean) {
        val sent = sending(n)
        try {
            val updated = remote.update(id, write(sent), sent.etag)
            settle(sent, updated)
            r.pushed++
        } catch (c: NotesConflictException) {
            val server = c.current?.takeUnless { it.pruned || it.content == null } ?: remote.get(id)
            val cur = store.get(n.localId) ?: return
            if (!retried && cur.knows(server)) {
                // The server holds the phone's own text (a write whose answer was lost) or the
                // text the phone last synced (only title/folder/star changed): not a conflict.
                val again = store.update(n.localId) {
                    it.copy(etag = server.etag ?: it.etag, syncedHash = server.content?.let(ContentHash::of) ?: it.syncedHash)
                } ?: return
                pushUpdate(again, id, r, retried = true)
                return
            }
            keepBoth(n, server, r)
        } catch (e: BrainApiException) {
            if (e.status != 404) throw e
            // Deleted on the server while edited here: the phone's text is created again.
            store.update(n.localId) { it.copy(remoteId = null, etag = null, syncedHash = null, sentHashes = emptyList()) }
            val again = store.get(n.localId) ?: return
            create(again)
            r.restored++
        }
    }

    /** The server's text is one this phone wrote or last synced. */
    private fun LocalNote.knows(server: RemoteNote): Boolean {
        val text = server.content ?: return false
        val h = ContentHash.of(text)
        return h == syncedHash || h in sentHashes
    }

    /** 412: the server's version wins in place, the phone's text survives as a conflict copy. */
    private suspend fun keepBoth(n: LocalNote, server: RemoteNote, r: Counter) {
        var mine: LocalNote? = null
        store.update(n.localId) { cur ->
            if (cur.content == server.content.orEmpty()) {
                // Same text on both sides (e.g. the same edit made twice): nothing to keep apart.
                // The phone's folder and star still win: they are pushed again with the new etag.
                cur.fromRemote(server).copy(
                    favorite = cur.favorite,
                    category = cur.category,
                    dirty = cur.rev != n.rev || cur.favorite != (server.favorite ?: cur.favorite) ||
                        cur.category != (server.category ?: cur.category),
                )
            } else {
                mine = cur
                cur.fromRemote(server).copy(dirty = false)
            }
        }
        val local = mine ?: run { r.pushed++; return }
        val now = clock()
        val copy = LocalNote(
            localId = newId(),
            title = conflictTitle(local.title.ifBlank { untitled }, now),
            content = local.content,
            category = local.category,
            favorite = false,
            modified = now,
            dirty = true,
            conflict = true,
        )
        store.insert(copy)
        r.conflicts++
        r.copies += copy.localId
        try {
            create(copy)
            r.pushed++
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            if (e.isNetwork) throw Stop(e)
            r.failed++   // stays dirty, in doubt: the next sync looks for it before creating it
        }
    }

    private suspend fun pushDelete(n: LocalNote, id: Long, r: Counter) {
        val server = try {
            remote.get(id)
        } catch (e: BrainApiException) {
            if (e.status == 404) { store.purge(n.localId); r.deletedThere++; return }
            throw e
        }
        if (n.etag != null && server.etag != null && server.etag != n.etag && !n.knows(server)) {
            // Changed elsewhere after the phone last saw it: deleting would lose that text.
            store.update(n.localId) { it.fromRemote(server).copy(deleted = false, dirty = false) }
            r.restored++
            return
        }
        try {
            remote.delete(id)
        } catch (e: BrainApiException) {
            if (e.status != 404) throw e
        }
        store.purge(n.localId)
        r.deletedThere++
    }

    /**
     * Before a write: the text about to be sent joins [LocalNote.sentHashes] (stored
     * first, so a lost answer is still recognised after the app is killed).
     */
    private suspend fun sending(n: LocalNote): LocalNote {
        val h = ContentHash.of(n.content)
        val cur = store.update(n.localId) { it.copy(sentHashes = ContentHash.remember(it.sentHashes, h)) }
        // what is sent is the snapshot [n] (its rev decides whether the note is clean after)
        return n.copy(sentHashes = cur?.sentHashes ?: n.sentHashes)
    }

    /** After a successful write: server id and etag; clean unless edited meanwhile. */
    private suspend fun settle(sent: LocalNote, server: RemoteNote) {
        store.update(sent.localId) { cur ->
            val untouched = cur.rev == sent.rev && !cur.deleted
            cur.copy(
                remoteId = server.id,
                etag = server.etag ?: cur.etag,
                dirty = !untouched || cur.deleted,
                modified = if (untouched) server.modified ?: cur.modified else cur.modified,
                title = if (untouched) server.title ?: cur.title else cur.title,
                readonly = server.readonly,
                syncedHash = ContentHash.of(server.content ?: sent.content),
                sentHashes = emptyList(),
            )
        }
    }

    // ── pull ────────────────────────────────────────────────────────────────

    private suspend fun pull(r: Counter) {
        val since = store.meta(META_LAST_MODIFIED)?.toLongOrNull()
        val listEtag = store.meta(META_LIST_ETAG)
        val page = guardedCall { remote.list(since, listEtag) } ?: return   // 304: nothing new (so no create in doubt landed either)
        // Creates in doubt, by the hash of each text they may have left on the server.
        val inDoubt = HashMap<String, String>()
        for (n in store.dirty()) {
            if (n.remoteId == null && !n.deleted) n.sentHashes.forEach { inDoubt[it] = n.localId }
        }
        val present = HashSet<Long>()
        for (rn in page.notes) {
            present += rn.id
            if (rn.pruned) {
                // Unchanged since the last pull, but unknown here: a note restored from the
                // trash (SPEC §74) keeps its old modified time. Fetch it whole.
                if (store.byRemoteId(rn.id) == null) guarded(r) {
                    val full = remote.get(rn.id)
                    store.insert(LocalNote(localId = newId(), title = "", content = "", modified = 0).fromRemote(full))
                    r.pulled++
                }
                continue
            }
            val local = store.byRemoteId(rn.id)
            if (local == null) {
                val orphan = rn.content?.let { inDoubt.remove(ContentHash.of(it)) }
                if (orphan != null && adopt(orphan, rn)) {
                    r.adopted++
                    inDoubt.values.removeAll { it == orphan }
                    continue
                }
                store.insert(LocalNote(localId = newId(), title = "", content = "", modified = 0).fromRemote(rn))
                r.pulled++
            } else if (!local.dirty && local.etag != rn.etag) {
                store.update(local.localId) { cur -> if (cur.dirty) null else cur.fromRemote(rn) }
                r.pulled++
            }
        }
        // Gone from the server.
        for (n in store.synced()) {
            val id = n.remoteId ?: continue
            if (id in present) continue
            when {
                n.deleted || !n.dirty -> { store.purge(n.localId); r.deletedHere++ }
                else -> {
                    // Edited here, deleted there: keep the text, create it again.
                    store.update(n.localId) { it.copy(remoteId = null, etag = null, syncedHash = null, sentHashes = emptyList()) }
                    guarded(r) {
                        val again = store.get(n.localId) ?: return@guarded
                        currentCoroutineContext().ensureActive()
                        withContext(NonCancellable) { create(again) }
                        r.restored++
                    }
                }
            }
        }
        page.lastModified?.let { store.setMeta(META_LAST_MODIFIED, it.toString()) }
        store.setMeta(META_LIST_ETAG, page.etag)
    }

    /**
     * A create in doubt found on the server: the local note takes its id and etag.
     * It stays dirty only if it changed since that create (the push after the pull sends it).
     */
    private suspend fun adopt(localId: String, rn: RemoteNote): Boolean {
        val out = store.update(localId) { cur ->
            if (cur.remoteId != null) return@update null
            val changed = cur.content != rn.content ||
                (rn.category != null && rn.category != cur.category) ||
                (rn.favorite != null && rn.favorite != cur.favorite)
            cur.copy(
                remoteId = rn.id,
                etag = rn.etag,
                title = if (changed) cur.title else rn.title ?: cur.title,
                modified = if (changed) cur.modified else rn.modified ?: cur.modified,
                readonly = rn.readonly,
                syncedHash = rn.content?.let(ContentHash::of),
                sentHashes = emptyList(),
                dirty = changed,
            )
        }
        return out?.remoteId == rn.id
    }

    // ── helpers ─────────────────────────────────────────────────────────────

    /**
     * `modified` is NOT sent: the server stamps the write with its own clock.
     * An offline edit carrying its (older) phone time would fall before other
     * devices' `prune_before` and they would never pull it.
     */
    private fun write(n: LocalNote) = NoteWrite(
        content = n.content,
        title = n.title.ifBlank { NoteTitles.fromContent(n.content).ifBlank { untitled } },
        category = n.category,
        favorite = n.favorite,
    )

    private suspend fun guarded(r: Counter, block: suspend () -> Unit) {
        try {
            block()
        } catch (e: CancellationException) {
            throw e
        } catch (s: Stop) {
            throw s
        } catch (e: BrainApiException) {
            if (e.isNetwork || e.isAuth || e.code == "notes.not_configured" || e.code == "notes.unavailable") throw Stop(e)
            r.failed++
            // only a definite refusal (4xx): a gateway timeout or 5xx is transient and may be adopted by the next sync
            if (r.refusedCode == null && e.status in 400..499 && e.status != 408 && e.status != 429) r.refusedCode = e.code
        }
    }

    private suspend fun <T> guardedCall(block: suspend () -> T): T = try {
        block()
    } catch (e: CancellationException) {
        throw e
    } catch (e: BrainApiException) {
        throw Stop(e)
    }

    private class Counter {
        var pushed = 0
        var pulled = 0
        var deletedHere = 0
        var deletedThere = 0
        var conflicts = 0
        var restored = 0
        var failed = 0
        /** Error code of the first note the server refused in this sync. */
        var refusedCode: String? = null
        var adopted = 0
        val copies = ArrayList<String>()
        fun report(offline: Boolean = false, error: BrainApiException? = null) =
            Report(pushed, pulled, deletedHere, deletedThere, conflicts, restored, failed, offline, error, copies.toList(), adopted)
    }

    companion object {
        const val META_LAST_SYNC = "last_sync"
        const val META_LAST_MODIFIED = "last_modified"
        const val META_LIST_ETAG = "list_etag"
        const val META_LAST_ERROR = "last_error"
    }
}

/** The server's version over [this], keeping the local id and edit counter. */
internal fun LocalNote.fromRemote(rn: RemoteNote): LocalNote = copy(
    remoteId = rn.id,
    etag = rn.etag ?: etag,
    title = rn.title ?: title,
    content = rn.content ?: content,
    category = rn.category ?: category,
    favorite = rn.favorite ?: favorite,
    modified = rn.modified ?: modified,
    readonly = rn.readonly,
    dirty = false,
    deleted = false,
    syncedHash = rn.content?.let(ContentHash::of) ?: syncedHash,
    sentHashes = emptyList(),
)
