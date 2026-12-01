// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import io.github.enricof64.eri.shared.widgets.TaskWidgetRow
import io.github.enricof64.eri.shared.widgets.TaskWidgetSnapshot
import io.github.enricof64.eri.shared.widgets.WidgetSnapshots
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone
import kotlin.time.Instant

/**
 * «Today» of the iOS widget (SPEC §471): the same selection as the Today view (overdue first, then today's, what is somebody else's
 * job left out), without the ticked-off ones and without subtasks. Pure; the Android widget does the same query by itself.
 */
object TaskWidget {
    fun snapshot(tasks: List<LocalTask>, me: String?, hiddenLists: Set<String>, now: Instant, zone: TimeZone, max: Int = WidgetSnapshots.MAX_ROWS): TaskWidgetSnapshot {
        val items = TaskBoard.rows(BoardView.Today, tasks.filter { it.listId !in hiddenLists }, null, now, zone, me, doneToday = false)
            .filterIsInstance<BoardRow.Item>().filter { it.depth == 0 }
        val rows = items.take(max).map { item ->
            val t = item.task
            val d = TaskBoard.due(t, zone)
            val time = d?.time?.let { "${it.hour.toString().padStart(2, '0')}:${it.minute.toString().padStart(2, '0')}" }
            TaskWidgetRow(t.localId, WidgetSnapshots.clip(t.fields.title), time, TaskBoard.isOverdue(t, now, zone))
        }
        return TaskWidgetSnapshot(updatedAt = now.epochSeconds, day = TaskBoard.today(now, zone).toString(), open = items.size, rows = rows)
    }

    /** Writes a fresh snapshot (through [write]) after every change of [store], at most one per burst. Cancel the returned job to stop. */
    fun feed(scope: CoroutineScope, store: TaskStore, clock: () -> Long, zone: () -> TimeZone = { TimeZone.currentSystemDefault() }, write: (String) -> Unit): Job =
        scope.launch {
            store.changes.collectLatest {
                delay(700)
                val hidden = store.meta(SyncEngine.META_HIDDEN_LISTS)?.split('\n')?.filter { it.isNotEmpty() }?.toSet().orEmpty()
                val snap = snapshot(store.all(), store.meta(SyncEngine.META_ME), hidden, Instant.fromEpochMilliseconds(clock()), zone())
                write(WidgetSnapshots.encode(snap))
            }
        }
}
