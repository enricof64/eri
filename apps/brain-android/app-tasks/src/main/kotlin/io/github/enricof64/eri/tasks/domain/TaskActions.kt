package io.github.enricof64.eri.tasks.domain

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.sync.SyncEngine
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter

/**
 * Every change the person makes, on the local store (offline first): the
 * screens, the notification buttons and the widget all go through here.
 * Each write bumps `rev`, marks the task dirty and calls [onLocalChange]
 * (sync soon, reschedule reminders, redraw the widget).
 */
class TaskActions(
    private val store: TaskStore,
    private val clock: () -> Long,
    private val newId: () -> String,
    private val zone: () -> ZoneId = { ZoneId.systemDefault() },
    private val onLocalChange: () -> Unit = {},
) {
    fun now(): ZonedDateTime = ZonedDateTime.ofInstant(Instant.ofEpochMilli(clock()), zone())

    suspend fun defaultListId(): String? =
        store.meta(SyncEngine.META_DEFAULT_LIST) ?: store.lists().firstOrNull { !it.readonly && !it.shared }?.id

    /** A new task from the quick-add line (or the editor). Null without any list to put it in. */
    suspend fun add(q: QuickAdd, listId: String? = null, parentUid: String? = null): LocalTask? {
        val lists = store.lists()
        val target = listId
            ?: q.listName?.let { n -> lists.firstOrNull { QuickAddParser.fold(it.name) == QuickAddParser.fold(n) }?.id }
            ?: defaultListId()
            ?: return null
        val reminders = q.reminderMin?.let { listOf(Reminder(beforeMin = it)) }.orEmpty()
        val f = TaskFields(title = q.title, due = q.due?.wire(), priority = q.priority, labels = q.labels,
            rrule = q.rrule, reminders = if (q.due != null) reminders else emptyList(), parentUid = parentUid)
        return add(f, target)
    }

    suspend fun add(f: TaskFields, listId: String): LocalTask {
        val t = LocalTask(localId = newId(), listId = listId, uid = newId(), fields = f,
            dirty = true, rev = 1, modified = clock())
        store.insert(t)
        onLocalChange()
        return t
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
     * Done / not done. A recurring task with a due date moves to its next
     * occurrence instead (open, new date), as on the server; the series over → done.
     */
    suspend fun setDone(localId: String, done: Boolean): LocalTask? {
        val stamp = now().toOffsetDateTime().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
        return edit(localId) { f ->
            val due = Due.parse(f.due, zone())
            if (done && !f.done && f.rrule != null && due != null) {
                val next = Recurrence.nextDue(due, f.rrule, after = now().toLocalDate())
                if (next != null) {
                    val delta = java.time.temporal.ChronoUnit.DAYS.between(due.date, next.date)
                    val start = Due.parse(f.start, zone())?.let { s ->
                        when (s) { is Due.Day -> Due.Day(s.date.plusDays(delta)); is Due.At -> Due.At(s.at.plusDays(delta)) }
                    }
                    return@edit f.copy(due = next.wire(), start = start?.wire() ?: f.start, rrule = Recurrence.advance(f.rrule))
                }
            }
            f.copy(done = done, completedAt = if (done) stamp else null)
        }
    }

    /** Snooze: tomorrow by default, keeping the time of day. */
    suspend fun snooze(localId: String, to: LocalDate? = null): LocalTask? = edit(localId) { f ->
        val target = to ?: now().toLocalDate().plusDays(1)
        f.copy(due = moveTo(Due.parse(f.due, zone()), target).wire())
    }

    /** Drag onto another day (Upcoming): same time, new day; no due → that day. */
    suspend fun reschedule(localId: String, day: LocalDate): LocalTask? = edit(localId) { f ->
        f.copy(due = moveTo(Due.parse(f.due, zone()), day).wire())
    }

    private fun moveTo(d: Due?, day: LocalDate): Due = when (d) {
        is Due.At -> Due.At(day.atTime(d.at.toLocalTime()).atZone(zone()))
        else -> Due.Day(day)
    }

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

    /** Undo of [delete] for one task (snackbar): only while the tombstone is still here. */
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
