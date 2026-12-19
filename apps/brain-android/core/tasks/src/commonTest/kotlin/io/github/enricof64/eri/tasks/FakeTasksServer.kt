// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.RemoteList
import io.github.enricof64.eri.tasks.data.RemoteTask
import io.github.enricof64.eri.tasks.data.SyncResponse
import io.github.enricof64.eri.tasks.data.TaskConflictException
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.sync.TasksRemote

/**
 * `/v1/tasks` in memory, with the server's rules: ctag per list, ETag per
 * task, 412 + current version on a stale If-Match, create idempotent on UID.
 * [offline] = every call fails like a dead network.
 */
class FakeTasksServer : TasksRemote {
    val lists = linkedMapOf("L1" to "Inbox", "L2" to "Casa")
    val tasks = LinkedHashMap<String, RemoteTask>()       // key: "<list>/<id>"
    private val ctags = HashMap<String, Int>()
    private var etags = 0
    var offline = false
    var calls = 0

    private fun key(l: String, id: String) = "$l/$id"
    private fun bump(l: String) { ctags[l] = (ctags[l] ?: 0) + 1 }
    /** Who the server says completes a task (the profile's user). */
    var completedBy: String? = null
    /** The profile's user id the server reports. */
    var me: String? = null
    /** Set = the server refuses a project on a task with this error code (it is gone / the list is shared). */
    var refuseProject: String? = null
    /** Set = the server refuses creating a task with this title (422 `tasks.invalid`); [refusedCreates] counts the attempts. */
    var refuseTitle: String? = null
    var refusedCreates = 0
    private fun check() { calls++; if (offline) throw BrainApiException(0, "network", "down") }

    /** What another client (Apple, Tasks.org, an ERI agent) writes. */
    fun put(listId: String, id: String, f: TaskFields, uid: String = id): RemoteTask {
        val t = RemoteTask(id = id, listId = listId, uid = uid, ref = "r$id", title = f.title, notes = f.notes, done = f.done,
            completedAt = f.completedAt, due = f.due, start = f.start, priority = f.priority, labels = f.labels,
            parentUid = f.parentUid, rrule = f.rrule, reminders = f.reminders, position = f.position, etag = "\"e${++etags}\"",
            assignedTo = f.assignedTo, projectId = f.projectId, createdBy = f.createdBy, completedBy = f.completedBy)
        tasks[key(listId, id)] = t
        bump(listId)
        return t
    }

    fun get(listId: String, id: String) = if (listId in lists) tasks[key(listId, id)] else null
    private fun listOrThrow(l: String) { if (l !in lists) throw BrainApiException(404, "tasks.not_found", "list not found") }
    fun remove(listId: String, id: String) { tasks.remove(key(listId, id)); bump(listId) }

    override suspend fun sync(known: Map<String, String>): SyncResponse {
        check()
        val ls = lists.map { (id, name) -> RemoteList(id, name, ctag = "c${ctags[id] ?: 0}") }
        val changed = ls.filter { known[it.id] != it.ctag }.associate { l -> l.id to tasks.values.filter { it.listId == l.id } }
        return SyncResponse(ls, changed, defaultListId = "L1", backend = "caldav", userId = me)
    }

    override suspend fun create(listId: String?, uid: String, f: TaskFields): RemoteTask {
        check()
        val l = listId ?: "L1"
        listOrThrow(l)
        if (f.title == refuseTitle) { refusedCreates++; throw BrainApiException(422, "tasks.invalid", "refused") }
        tasks.values.firstOrNull { it.listId == l && it.uid == uid }?.let { return it }
        if (f.projectId != null) refuseProject?.let { throw BrainApiException(422, it, "project refused") }
        return put(l, "$uid.ics", f, uid)
    }

    override suspend fun update(listId: String, id: String, f: TaskFields, keys: Set<String>, ifMatch: String?): RemoteTask {
        check()
        val cur = get(listId, id) ?: throw BrainApiException(404, "tasks.not_found", "gone")
        if (ifMatch != null && ifMatch != cur.etag) throw TaskConflictException(cur)
        val body = TasksApi.fieldsJson(f, keys)
        var n = cur.fields
        if ("title" in body) n = n.copy(title = f.title)
        if ("notes" in body) n = n.copy(notes = f.notes)
        if ("done" in body) n = n.copy(done = f.done, completedAt = f.completedAt)
        if ("due" in body) n = n.copy(due = f.due)
        if ("priority" in body) n = n.copy(priority = f.priority)
        if ("labels" in body) n = n.copy(labels = f.labels)
        if ("parent_uid" in body) n = n.copy(parentUid = f.parentUid)
        if ("rrule" in body) n = n.copy(rrule = f.rrule)
        if ("reminders" in body) n = n.copy(reminders = f.reminders)
        if ("position" in body) n = n.copy(position = f.position)
        if ("assigned_to" in body) n = n.copy(assignedTo = f.assignedTo)
        if ("project_id" in body) {
            if (f.projectId != null) refuseProject?.let { throw BrainApiException(422, it, "project refused") }
            n = n.copy(projectId = f.projectId)
        }
        if ("done" in body) n = n.copy(completedBy = if (f.done) completedBy else null)
        return put(listId, id, n, cur.uid)
    }

    override suspend fun move(listId: String, id: String, toList: String, ifMatch: String?): RemoteTask {
        check()
        listOrThrow(toList)
        val cur = get(listId, id) ?: throw BrainApiException(404, "tasks.not_found", "gone")
        if (ifMatch != null && ifMatch != cur.etag) throw TaskConflictException(cur)
        remove(listId, id)
        return put(toList, id, cur.fields, cur.uid)
    }

    override suspend fun delete(listId: String, id: String, ifMatch: String?) {
        check()
        val cur = get(listId, id) ?: return
        if (ifMatch != null && ifMatch != cur.etag) throw TaskConflictException(cur)
        remove(listId, id)
    }
}
