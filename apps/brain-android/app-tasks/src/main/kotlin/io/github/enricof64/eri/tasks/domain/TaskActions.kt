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
import kotlinx.datetime.toKotlinTimeZone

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
    // The store-level writes (add, edit, delete, restore, reorder, move) are shared with iOS: TaskOps in :core:tasks.
    private val ops = TaskOps(store, clock, newId, { zone().toKotlinTimeZone() }, onLocalChange)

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

    suspend fun add(f: TaskFields, listId: String): LocalTask = ops.add(f, listId)

    suspend fun edit(localId: String, listId: String? = null, change: (TaskFields) -> TaskFields): LocalTask? =
        ops.edit(localId, listId, change)

    /**
     * Done / not done. A recurring task with a due date moves to its next
     * occurrence instead (open, new date), as on the server; the series over → done.
     */
    suspend fun setDone(localId: String, done: Boolean): LocalTask? {
        val stamp = now().toOffsetDateTime().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)
        return edit(localId) { f ->
            val due = Due.parse(f.due, zone())
            if (done && !f.done && f.rrule != null && due != null) {
                val next = Recurrence.nextDue(due, f.rrule!!, after = now().toLocalDate())
                if (next != null) {
                    val delta = java.time.temporal.ChronoUnit.DAYS.between(due.date, next.date)
                    val start = Due.parse(f.start, zone())?.let { s ->
                        when (s) { is Due.Day -> Due.Day(s.date.plusDays(delta)); is Due.At -> Due.At(s.at.plusDays(delta)) }
                    }
                    return@edit f.copy(due = next.wire(), start = start?.wire() ?: f.start, rrule = Recurrence.advance(f.rrule!!))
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
    suspend fun delete(localId: String) = ops.delete(localId)

    /** Undo of [delete] for one task (snackbar): only while the tombstone is still here. */
    suspend fun restore(task: LocalTask) = ops.restore(task)

    /** Manual order inside a list: positions spaced by 1024, only changed rows are written. */
    suspend fun reorder(orderedLocalIds: List<String>) = ops.reorder(orderedLocalIds)

    suspend fun move(localId: String, listId: String) = ops.move(localId, listId)
}
