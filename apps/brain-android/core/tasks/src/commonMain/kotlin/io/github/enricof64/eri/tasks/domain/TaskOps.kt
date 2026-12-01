// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.plus
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

/**
 * Every change the person makes to the tasks, on the local store (offline first). Each write bumps `rev`, marks the
 * task dirty and calls [onLocalChange] (sync soon). The store-level part of the Android app's `TaskActions` (which
 * delegates here) plus what iOS needs on top: done with recurrence, due dates, subtasks.
 */
class TaskOps(
    private val store: TaskStore,
    private val clock: () -> Long,
    private val newId: () -> String,
    private val zone: () -> TimeZone = { TimeZone.currentSystemDefault() },
    private val onLocalChange: () -> Unit = {},
) {
    fun now(): Instant = Instant.fromEpochMilliseconds(clock())

    fun today(): LocalDate = Instant.fromEpochMilliseconds(clock()).toLocalDateTime(zone()).date

    suspend fun defaultListId(): String? =
        store.meta(SyncEngine.META_DEFAULT_LIST) ?: store.lists().firstOrNull { !it.readonly && !it.shared }?.id

    suspend fun add(f: TaskFields, listId: String): LocalTask {
        val t = LocalTask(localId = newId(), listId = listId, uid = newId(), fields = f,
            dirty = true, rev = 1, modified = clock())
        store.insert(t)
        onLocalChange()
        return t
    }

    /** A new task with just a title, in [listId] or the default list; null without any list to put it in. */
    suspend fun addTitle(title: String, listId: String? = null, due: String? = null, parentUid: String? = null): LocalTask? {
        val target = listId ?: defaultListId() ?: return null
        val clean = title.trim().takeIf { it.isNotEmpty() } ?: return null
        return add(TaskFields(title = clean, due = due, parentUid = parentUid), target)
    }

    /**
     * A new task from the parsed quick-add line (same rules as the Android app): the written `#list` wins over
     * [listId], then the default list; a series or a time brings its reminder; [defaultDue] fills a missing date.
     */
    suspend fun addParsed(q: ParsedQuickAdd, listId: String? = null, defaultDue: String? = null, parentUid: String? = null): LocalTask? {
        val lists = store.lists()
        val written = q.listName?.let { n -> lists.firstOrNull { NaturalQuickAdd.fold(it.name) == NaturalQuickAdd.fold(n) && !it.readonly }?.id }
        val target = written ?: listId ?: defaultListId() ?: return null
        val due = q.due?.wire() ?: defaultDue
        val reminders = if (q.due != null) q.reminderMin?.let { listOf(Reminder(beforeMin = it)) }.orEmpty() else emptyList()
        return add(TaskFields(title = q.title, due = due, priority = q.priority, labels = q.labels, rrule = q.rrule,
            reminders = reminders, parentUid = parentUid), target)
    }

    suspend fun edit(localId: String, listId: String? = null, change: (TaskFields) -> TaskFields): LocalTask? {
        val out = store.update(localId) { t ->
            val f = change(t.fields)
            if (f == t.fields && (listId == null || listId == t.listId)) null
            else t.copy(fields = f, listId = listId ?: t.listId, dirty = true, rev = t.rev + 1, modified = clock())
        }
        onLocalChange()
        return out
    }

    /**
     * Done / not done. A recurring task with a due date moves to its next occurrence instead (open, new date), as on
     * the server; the series over → done.
     */
    suspend fun setDone(localId: String, done: Boolean): LocalTask? {
        val now = Instant.fromEpochMilliseconds(clock())
        val tz = zone()
        val stamp = Dues.atWire(now.toLocalDateTime(tz).date, now.toLocalDateTime(tz).time, tz)
        return edit(localId) { f ->
            val due = Dues.parse(f.due, tz)
            if (done && !f.done && f.rrule != null && due != null) {
                val next = RecurrenceRules.nextDate(due.date, f.rrule, after = today())
                if (next != null) {
                    val delta = Dues.daysBetween(due.date, next)
                    val start = Dues.parse(f.start, tz)?.plusDays(delta)
                    return@edit f.copy(due = due.onDay(next).wire(), start = start?.wire() ?: f.start, rrule = RecurrenceRules.advance(f.rrule))
                }
            }
            f.copy(done = done, completedAt = if (done) stamp else null)
        }
    }

    /** Sets (or clears, [day] null) the due day, keeping the time of day if the task has one. */
    suspend fun setDueDay(localId: String, day: LocalDate?): LocalTask? = edit(localId) { f ->
        if (day == null) f.copy(due = null)
        else f.copy(due = (Dues.parse(f.due, zone())?.onDay(day)?.wire() ?: day.toString()))
    }

    /** Tomorrow by default, keeping the time of day. */
    suspend fun snooze(localId: String, to: LocalDate? = null): LocalTask? = setDueDay(localId, to ?: today().plus(1, DateTimeUnit.DAY))

    /** Deleted with its subtasks; tombstones until the server has deleted them. */
    suspend fun delete(localId: String) {
        val t = store.get(localId) ?: return
        val all = store.all()
        val doomed = ArrayList<LocalTask>()
        fun collect(x: LocalTask) {
            doomed += x
            all.filter { it.fields.parentUid == x.uid && !it.deleted && it !in doomed }.forEach(::collect)
        }
        collect(t)
        for (x in doomed) {
            if (x.remoteId == null) store.purge(x.localId)
            else store.update(x.localId) { it.copy(deleted = true, dirty = true, rev = it.rev + 1, modified = clock()) }
        }
        onLocalChange()
    }

    /** Undo of [delete] for one task: only while the tombstone is still here. */
    suspend fun restore(task: LocalTask) {
        if (store.get(task.localId) == null) store.insert(task.copy(remoteId = null, remoteListId = null, etag = null, base = null, dirty = true))
        else store.update(task.localId) { it.copy(deleted = false, dirty = true, rev = it.rev + 1) }
        onLocalChange()
    }

    /** Manual order inside a list: positions spaced by 1024, only changed rows are written. */
    suspend fun reorder(orderedLocalIds: List<String>) {
        orderedLocalIds.forEachIndexed { i, id ->
            val pos = (i + 1) * 1024L
            store.update(id) { t ->
                if (t.fields.position == pos) null
                else t.copy(fields = t.fields.copy(position = pos), dirty = true, rev = t.rev + 1, modified = clock())
            }
        }
        onLocalChange()
    }

    suspend fun move(localId: String, listId: String) = edit(localId, listId = listId) { it }
}
