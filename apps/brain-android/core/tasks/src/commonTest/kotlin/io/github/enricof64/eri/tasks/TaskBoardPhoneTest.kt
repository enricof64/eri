// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskBoard
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The options the Android phone app asks of [TaskBoard] (hidden lists, a header for every upcoming day, flat dated
 * views, search, whole days late, «X of N done»), plus the shared-list rules (SPEC §36.9). Moved from the Android
 * app's `RedesignTest` / `SharedListsTest` when its own view engine went away. «Now» = Tuesday 13 October 2026, 10:00, Rome.
 */
class TaskBoardPhoneTest {
    private val zone = TimeZone.of("Europe/Rome")
    private val now = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone)
    private fun t(id: String, due: String?, done: Boolean = false, list: String = "L1", assigned: String? = null, parent: String? = null,
                  title: String = id, labels: List<String> = emptyList()) =
        LocalTask(id, list, id, TaskFields(title, due = due, done = done, assignedTo = assigned, parentUid = parent, labels = labels))

    private fun ids(rows: List<BoardRow>) = rows.filterIsInstance<BoardRow.Item>().map { it.task.localId }
    private fun phone(v: BoardView, tasks: List<LocalTask>, me: String? = null, hidden: Set<String> = emptySet(), showDone: Boolean = false) =
        TaskBoard.rows(v, tasks, "L1", now, zone, me, showDone = showDone, doneToday = true, hiddenLists = hidden, emptyDays = true, nestDated = false)

    @Test fun todayKeepsWhatWasTickedOffTodayAndCountsProgress() {
        val tasks = listOf(
            t("late", "2026-10-11"), t("open", "2026-10-13"), t("done", "2026-10-13", done = true),
            t("theirs", "2026-10-13", assigned = "bob"), t("tomorrow", "2026-10-14"),
        )
        assertEquals(listOf("late", "open"), ids(TaskBoard.rows(BoardView.Today, tasks, "L1", now, zone, "alice", doneToday = false)))
        assertEquals(listOf("late", "done", "open"), ids(TaskBoard.rows(BoardView.Today, tasks, "L1", now, zone, "alice", doneToday = true)))
        assertEquals(1 to 2, TaskBoard.todayProgress(tasks, emptySet(), now, zone, me = "alice"))
        assertEquals(2, TaskBoard.lateDays(tasks[0], now, zone))
        assertEquals(0, TaskBoard.lateDays(tasks[1], now, zone))
        val counts = TaskBoard.counts(tasks, "L1", now, zone, "alice")
        assertEquals(1, counts["upcoming"]); assertEquals(1, counts["completed"])
    }

    @Test fun hiddenListsStayOutExceptInTheListItself() {
        val tasks = listOf(t("a", "2026-10-13"), t("event", "2026-10-13", list = "L3"), t("old", "2026-10-10", list = "L3"))
        val hidden = setOf("L3")
        assertEquals(listOf("a"), ids(phone(BoardView.Today, tasks, hidden = hidden)))
        assertEquals(1, TaskBoard.counts(tasks, "L1", now, zone, hiddenLists = hidden)["today"])
        assertEquals(0 to 1, TaskBoard.todayProgress(tasks, hidden, now, zone))
        assertEquals(listOf("old", "event"), ids(phone(BoardView.InList("L3"), tasks, hidden = hidden)))
    }

    @Test fun upcomingHasAHeaderForEveryDayAndDatedViewsAreFlat() {
        val tasks = listOf(t("u1", null, title = "Parent"), t("c", "2026-10-14", parent = "u1"), t("p2", "2026-10-14"))
        val up = phone(BoardView.Upcoming, tasks)
        val days = up.filterIsInstance<BoardRow.Header>().filter { it.kind == BoardRow.Kind.DAY }.mapNotNull { it.day }
        assertEquals(14, days.size)
        assertEquals(LocalDate(2026, 10, 14), days.first())
        assertTrue(up.filterIsInstance<BoardRow.Item>().all { it.depth == 0 }, "flat")
        // the iOS flavour (defaults): only the days with something
        val ios = TaskBoard.rows(BoardView.Upcoming, tasks, "L1", now, zone)
        assertEquals(1, ios.filterIsInstance<BoardRow.Header>().size)
    }

    @Test fun searchIgnoresAccentsAndCaseAndKeepsDoneLast() {
        val tasks = listOf(t("a", null, title = "Città: carta d'identità", labels = listOf("Comune")),
            t("b", null, done = true, title = "Altra carta di Citta Comune"), t("c", null, title = "Altro"))
        assertEquals(listOf("a", "b"), ids(phone(BoardView.Search("citta COMUNE"), tasks)))
        assertEquals(emptyList(), phone(BoardView.Search("  "), tasks))
        assertEquals("search:x", BoardView.Search("x").key()); assertEquals(BoardView.Search("x"), BoardView.of("search:x"))
    }

    @Test fun othersJobsStayOutOfTodayButNotOutOfTheList() {
        val tasks = listOf(
            t("Mine", "2026-10-13", list = "S", assigned = "bob"), t("Alice's", "2026-10-13", list = "S", assigned = "alice"),
            t("Nobody's", "2026-10-13", list = "S"),
        )
        assertEquals(listOf("Mine", "Nobody's"), ids(phone(BoardView.Today, tasks, me = "bob")).sorted())
        assertEquals(3, ids(phone(BoardView.InList("S"), tasks, me = "bob")).size)
        assertEquals(listOf("Mine"), ids(phone(BoardView.Assigned, tasks, me = "bob")))
        val counts = TaskBoard.counts(tasks, null, now, zone, me = "bob")
        assertEquals(2, counts["today"]); assertEquals(1, counts["assigned"])
        // never synced (me unknown): nothing hidden
        assertEquals(3, ids(phone(BoardView.Today, tasks)).size)
        assertEquals("assigned", BoardView.Assigned.key()); assertEquals(BoardView.Assigned, BoardView.of("assigned"))
    }

    @Test fun labelsOfDoneTasksOnlyOnRequest() {
        val tasks = listOf(t("a", null, labels = listOf("Casa")), t("b", null, done = true, labels = listOf("Lavoro")))
        assertEquals(listOf("Casa"), TaskBoard.labels(tasks))
        assertEquals(listOf("Casa", "Lavoro"), TaskBoard.labels(tasks, includeDone = true))
    }
}
