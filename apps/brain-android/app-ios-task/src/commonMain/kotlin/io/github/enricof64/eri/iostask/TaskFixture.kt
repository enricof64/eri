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
}
