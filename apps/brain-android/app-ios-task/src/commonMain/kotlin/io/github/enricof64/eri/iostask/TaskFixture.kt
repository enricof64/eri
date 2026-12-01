// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iostask

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.Dues
import kotlinx.datetime.LocalTime
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.sync.SyncEngine
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.TimeZone
import kotlinx.datetime.plus
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

/** Invented tasks for the debug launch argument `-eriDevFixture`: lists, due days, priorities, a series, subtasks. Never real data. */
object TaskFixture {
    suspend fun seed(store: TaskStore, clock: () -> Long) {
        val today = Instant.fromEpochMilliseconds(clock()).toLocalDateTime(TimeZone.currentSystemDefault()).date
        fun day(n: Int) = today.plus(n, DateTimeUnit.DAY).toString()
        store.setLists(listOf(LocalList("inbox", "Inbox"), LocalList("home", "Home"), LocalList("work", "Studio")))
        store.setMeta(SyncEngine.META_DEFAULT_LIST, "inbox")
        var n = 0
        suspend fun put(list: String, f: TaskFields, uid: String? = null) {
            val id = ++n
            store.insert(LocalTask(localId = "l$id", listId = list, uid = uid ?: "u$id", fields = f, rev = 1, modified = clock()))
        }
        put("inbox", TaskFields("Call the plumber", due = day(-2), priority = 3))
        put("inbox", TaskFields("Pay the electricity bill", due = day(0), priority = 2))
        put("home", TaskFields("Water the plants", due = day(0), rrule = "FREQ=WEEKLY;BYDAY=MO,TH"))
        put("home", TaskFields("Plan the weekend trip", due = day(0)), uid = "trip")
        put("home", TaskFields("Book the train", parentUid = "trip", due = day(0)))
        put("home", TaskFields("Pack the bags", parentUid = "trip", done = true, due = day(0)))
        put("work", TaskFields("Prepare the quarterly slides", due = day(2), priority = 1))
        put("work", TaskFields("Review the budget draft", due = day(5)))
        put("inbox", TaskFields("Renew the library card"))
        put("home", TaskFields("Call the dentist", due = Dues.atWire(today.plus(1, DateTimeUnit.DAY), LocalTime(15, 0), TimeZone.currentSystemDefault()),
            labels = listOf("health"), reminders = listOf(Reminder(beforeMin = 30))))
        put("inbox", TaskFields("Order new running shoes", done = true, completedAt = day(-1)))
    }

    /** The invented day plan of the fixture («Plan the day» with no server): the tasks of the fixture, in an order. */
    suspend fun plan(clock: () -> Long): io.github.enricof64.eri.tasks.data.DayPlan {
        val today = Instant.fromEpochMilliseconds(clock()).toLocalDateTime(TimeZone.currentSystemDefault()).date.toString()
        kotlinx.coroutines.delay(900)
        return io.github.enricof64.eri.tasks.data.DayPlan(
            date = today, overdue = 1, today = 4, source = "rules",
            text = "Start with the plumber, then the electricity bill; the trip can wait for the afternoon.",
            items = listOf(
                io.github.enricof64.eri.tasks.data.PlanItem(ref = "u1", id = "x1", title = "Call the plumber", at = "09:00", overdueDays = 2, note = "overdue"),
                io.github.enricof64.eri.tasks.data.PlanItem(ref = "u2", id = "x2", title = "Pay the electricity bill", at = "10:30"),
                io.github.enricof64.eri.tasks.data.PlanItem(ref = "trip", id = "x4", title = "Plan the weekend trip", at = "17:00"),
            ),
        )
    }

    /** Invented steps for «Break into steps» in the fixture. */
    suspend fun steps(t: LocalTask): List<String> {
        kotlinx.coroutines.delay(700)
        return listOf("Decide what you need", "Do the first part", "Check and finish")
    }
}
