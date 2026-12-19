// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.sync

import io.github.enricof64.eri.core.sync.SyncOutcome
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.RemoteTask
import io.github.enricof64.eri.tasks.data.SyncResponse
import io.github.enricof64.eri.tasks.data.TaskConflictException
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.dirty
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** What the sync engine needs from the server (SPEC §36.3). */
interface TasksRemote {
    suspend fun sync(known: Map<String, String>): SyncResponse
    suspend fun create(listId: String?, uid: String, f: TaskFields): RemoteTask
    suspend fun update(listId: String, id: String, f: TaskFields, keys: Set<String>, ifMatch: String?): RemoteTask
    suspend fun move(listId: String, id: String, toList: String, ifMatch: String?): RemoteTask
    suspend fun delete(listId: String, id: String, ifMatch: String?)
}

/** One profile's API (see [of]): a profile switch never redirects its sync. */
class ApiTasksRemote(private val api: suspend () -> TasksApi) : TasksRemote {
    override suspend fun sync(known: Map<String, String>) = api().sync(known)
    override suspend fun create(listId: String?, uid: String, f: TaskFields) = api().create(listId, uid, f)
    override suspend fun update(listId: String, id: String, f: TaskFields, keys: Set<String>, ifMatch: String?) =
        api().update(listId, id, f, keys, ifMatch)
    override suspend fun move(listId: String, id: String, toList: String, ifMatch: String?) = api().move(listId, id, toList, ifMatch)
    override suspend fun delete(listId: String, id: String, ifMatch: String?) = api().delete(listId, id, ifMatch)

    companion object {
        /**
         * The API of EXACTLY [profileId], the owner of the local database
         * (report-2 #1). A removed profile answers `no_profile` with status 0:
         * the sync stops as if offline and keeps its queue.
         */
        fun of(repository: BrainRepository, http: io.ktor.client.HttpClient, profileId: String) = ApiTasksRemote(apiOf(repository, http, profileId))

        /** The same lookup for the calls that are not sync (the day plan, «Break into steps»). */
        fun apiOf(repository: BrainRepository, http: io.ktor.client.HttpClient, profileId: String): suspend () -> TasksApi = {
            val p = repository.profiles.state.value.profiles.firstOrNull { it.id == profileId }
                ?: throw BrainApiException(0, "no_profile", "profile removed")
            val token = repository.profiles.token(p.id) ?: throw BrainApiException(401, "no_token", "no token")
            TasksApi(p.serverUrl, token, http)
        }
    }
}

/**
 * Push the phone's changes, then pull what changed elsewhere (SPEC §36.3):
 *
 * - push, oldest first and parents before subtasks: new → POST with the
 *   phone's UID (a retried create is the same task); moved → `move`; edited →
 *   PATCH of the changed fields with `If-Match`; deleted → DELETE with
 *   `If-Match`. A task is marked clean only if it was not edited meanwhile.
 * - 412 → [TaskMerge] (three-way, field by field) and one more PATCH; a delete
 *   that meets a change elsewhere gives way (the task comes back); edited here
 *   but deleted there → created again.
 * - pull: `/sync` with the ctag of every list; only lists that moved come
 *   back, in full. Clean local copies follow the server; dirty ones wait for
 *   their push. A list gone (deleted, unshared) takes its clean tasks with it;
 *   unsent edits move to the default list.
 * - a network error stops the sync (everything stays queued).
 */
class SyncEngine(
    private val store: TaskStore,
    private val remote: TasksRemote,
    private val clock: () -> Long,
    private val newId: () -> String,
) {
    data class Report(override val offline: Boolean = false, val error: String? = null, val pushed: Int = 0,
                      val pulled: Int = 0, val merged: Int = 0) : SyncOutcome

    private val mutex = Mutex()

    suspend fun sync(): Report = mutex.withLock {
        var pushed = 0
        var merged = 0
        // tasks the server refused in THIS sync (local id -> error code): not sent a second time, and the
        // error stays visible instead of being cleared by the end of an otherwise successful sync
        val refused = LinkedHashMap<String, String>()
        try {
            val first = push(refused)
            pushed += first.first; merged += first.second
            val pulled = pull()
            if (store.dirty().any { it.localId !in refused }) {
                val again = push(refused)
                pushed += again.first; merged += again.second
            }
            store.setMeta(META_LAST_SYNC, clock().toString())
            store.setMeta(META_LAST_ERROR, refused.values.firstOrNull())
            Report(error = refused.values.firstOrNull(), pushed = pushed, pulled = pulled, merged = merged)
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            if (e.isNetwork) return@withLock Report(offline = true, pushed = pushed, merged = merged)
            store.setMeta(META_LAST_ERROR, e.code)
            Report(error = e.code, pushed = pushed, merged = merged)
        }
    }

    // ── push ────────────────────────────────────────────────────────────────
    private suspend fun push(refused: MutableMap<String, String>): Pair<Int, Int> {
        var n = 0
        var merged = 0
        val queue = store.dirty().filter { it.localId !in refused }.sortedWith(compareBy<LocalTask>({ it.fields.parentUid != null }, { it.modified }))
        for (q in queue) {
            val t = store.get(q.localId) ?: continue
            if (!t.dirty) continue
            try {
                if (pushOne(t)) merged++
                n++
            } catch (e: BrainApiException) {
                // network / auth / server down: stop and keep the queue; a task the server
                // refuses (422, read-only list) must not block the others
                if (e.isNetwork || e.isAuth || e.status >= 500 || e.status == 503) throw e
                refused[q.localId] = e.code
            }
        }
        return n to merged
    }

    /** True when a conflict was merged. */
    private suspend fun pushOne(t: LocalTask): Boolean {
        val rev = t.rev
        if (t.deleted) {
            if (t.remoteId == null || t.remoteListId == null) { store.purge(t.localId); return false }
            try {
                remote.delete(t.remoteListId, t.remoteId, t.etag)
                store.purge(t.localId)
            } catch (e: TaskConflictException) {
                val cur = e.current
                if (cur == null) store.purge(t.localId)
                else store.update(t.localId) { adopt(it.copy(deleted = false), cur, it.rev) }   // changed elsewhere: it stays
                return true
            } catch (e: BrainApiException) {
                if (e.status == 404) store.purge(t.localId) else throw e
            }
            return false
        }
        if (t.remoteId == null || t.remoteListId == null) {
            val r = try {
                remote.create(t.listId, t.uid, t.fields)
            } catch (e: BrainApiException) {
                if (projectRefused(t, e)) return false else throw e
            }
            saved(t.localId, r, rev)
            return false
        }
        var cur = t
        if (cur.listId != cur.remoteListId) {
            val r = try {
                remote.move(cur.remoteListId!!, cur.remoteId!!, cur.listId, cur.etag)
            } catch (e: TaskConflictException) {
                // move the server's current version; the field changes follow below
                val now = e.current ?: return recreate(cur)
                remote.move(cur.remoteListId!!, cur.remoteId!!, cur.listId, now.etag)
            } catch (e: BrainApiException) {
                if (e.status == 404) return recreate(cur) else throw e
            }
            cur = store.update(cur.localId) { it.copy(remoteId = r.id, remoteListId = r.listId, etag = r.etag) } ?: return false
        }
        val keys = TasksApi.changedKeys(cur.base, cur.fields)
        if (keys.isEmpty()) {
            store.update(cur.localId) { if (it.rev == rev) it.copy(dirty = false) else null }
            return false
        }
        return try {
            val r = remote.update(cur.remoteListId!!, cur.remoteId!!, cur.fields, keys, cur.etag)
            saved(cur.localId, r, rev)
            false
        } catch (e: TaskConflictException) {
            val server = e.current ?: run { recreate(cur); return true }
            val mergedFields = TaskMerge.merge(cur.base, cur.fields, server.fields)
            val k2 = TasksApi.changedKeys(server.fields, mergedFields)
            if (k2.isEmpty()) {
                saved(cur.localId, server, rev)
            } else {
                // remember the server version as the new base, then try once more
                store.update(cur.localId) {
                    it.copy(fields = if (it.rev == rev) mergedFields else TaskMerge.merge(server.fields, it.fields, mergedFields),
                        base = server.fields, etag = server.etag)
                }
                try {
                    val r = remote.update(server.listId, server.id, mergedFields, k2, server.etag)
                    saved(cur.localId, r, rev)
                } catch (_: TaskConflictException) {
                    // changed again meanwhile: the next sync merges once more
                }
            }
            true
        } catch (e: BrainApiException) {
            when {
                e.status == 404 -> { recreate(cur); true }
                projectRefused(cur, e) -> false
                else -> throw e
            }
        }
    }

    /**
     * The server refused the project of a task (it is gone, no longer visible, or the task sits in a list that was shared
     * meanwhile): the project goes back to what the server last had and the task keeps its other edits, which the retry
     * then sends. Without this the one refused key would block every later edit of that task.
     */
    private suspend fun projectRefused(t: LocalTask, e: BrainApiException): Boolean {
        if (e.status != 422 || e.code !in PROJECT_REFUSED) return false
        store.setMeta(META_LAST_ERROR, e.code)
        store.update(t.localId) { it.copy(fields = it.fields.copy(projectId = it.base?.projectId), dirty = true, rev = it.rev + 1) }
        return true
    }

    /** Edited here, deleted there: created again (same UID). */
    private suspend fun recreate(t: LocalTask): Boolean {
        val r = remote.create(t.listId, t.uid, t.fields)
        saved(t.localId, r, t.rev)
        return true
    }

    /** The server accepted [r]: it becomes the base; the task is clean unless edited meanwhile. */
    private suspend fun saved(localId: String, r: RemoteTask, sentRev: Long) {
        val oldUid = store.get(localId)?.uid
        store.update(localId) { adopt(it, r, sentRev) }
        // Vikunja numbers its tasks: subtasks made offline pointed at the phone's UID
        if (r.uid.isNotBlank() && oldUid != null && r.uid != oldUid) {
            store.all().filter { it.fields.parentUid == oldUid }.forEach { c ->
                store.update(c.localId) { it.copy(fields = it.fields.copy(parentUid = r.uid), dirty = true, rev = it.rev + 1) }
            }
        }
    }

    private fun adopt(cur: LocalTask, r: RemoteTask, sentRev: Long): LocalTask {
        val untouched = cur.rev == sentRev
        return cur.copy(
            remoteId = r.id, remoteListId = r.listId, etag = r.etag, base = r.fields,
            uid = r.uid.ifBlank { cur.uid }, ref = r.ref.ifBlank { null },
            listId = if (untouched) r.listId else cur.listId,
            fields = if (untouched) r.fields else cur.fields,
            dirty = !untouched, modified = if (untouched) cur.modified else clock(),
        )
    }

    // ── pull ────────────────────────────────────────────────────────────────
    private suspend fun pull(): Int {
        val lists = store.lists()
        val known = lists.mapNotNull { l -> l.ctag?.let { l.id to it } }.toMap()
        val resp = remote.sync(known)
        var n = 0
        val all = store.all()
        for ((listId, remoteTasks) in resp.changed) {
            val byId = remoteTasks.associateBy { it.id }
            val locals = all.filter { it.remoteListId == listId && it.remoteId != null }
            for (l in locals) {
                val r = byId[l.remoteId]
                when {
                    r == null && (!l.dirty || l.deleted) -> store.purge(l.localId)
                    r == null -> store.update(l.localId) { it.copy(remoteId = null, remoteListId = null, etag = null, base = null) }
                    !l.dirty && (r.etag != l.etag || r.fields != l.fields) -> {
                        store.update(l.localId) { if (it.dirty) null else adopt(it, r, it.rev) }
                        n++
                    }
                }
            }
            val knownIds = locals.mapNotNull { it.remoteId }.toSet()
            for (r in remoteTasks) {
                if (r.id in knownIds) continue
                // a create whose answer was lost: same UID, not linked yet
                val orphan = all.firstOrNull { it.remoteId == null && r.uid.isNotBlank() && it.uid == r.uid }
                if (orphan != null) {
                    store.update(orphan.localId) { adopt(it, r, -1) }
                } else {
                    store.insert(LocalTask(
                        localId = newId(), listId = r.listId, uid = r.uid.ifBlank { r.id }, fields = r.fields,
                        remoteId = r.id, remoteListId = r.listId, etag = r.etag, base = r.fields,
                        ref = r.ref.ifBlank { null }, modified = clock(),
                    ))
                }
                n++
            }
        }
        // lists that disappeared (deleted, unshared)
        val alive = resp.lists.map { it.id }.toSet()
        val gone = lists.map { it.id }.filter { it !in alive }.toSet()
        if (gone.isNotEmpty()) {
            for (t in store.all().filter { it.listId in gone || it.remoteListId in gone }) {
                if (!t.dirty || t.deleted) store.purge(t.localId)
                else store.update(t.localId) {
                    it.copy(listId = resp.defaultListId ?: it.listId, remoteId = null, remoteListId = null, etag = null, base = null)
                }
            }
        }
        store.setLists(resp.lists.map {
            LocalList(it.id, it.name, it.color, if (it.id in resp.errors) null else it.ctag, it.readonly, it.shared, it.owner, it.sharedOut,
                it.key, it.members, it.notify)
        })
        resp.userId?.let { store.setMeta(META_ME, it) }
        store.setMeta(META_DEFAULT_LIST, resp.defaultListId)
        resp.backend?.let { store.setMeta(META_BACKEND, it) }
        return n
    }

    companion object {
        /** Server answers meaning «this project cannot be set on this task» (`tasks.project_*`). */
        val PROJECT_REFUSED = setOf("tasks.project_not_found", "tasks.project_shared_list")
        const val META_LAST_SYNC = "last_sync"
        const val META_LAST_ERROR = "last_error"
        const val META_DEFAULT_LIST = "default_list"
        const val META_BACKEND = "backend"
        const val META_HIDDEN_LISTS = "hidden_lists"
        /** The profile's own user id (assignment, «created by you»). */
        const val META_ME = "me"
    }
}
