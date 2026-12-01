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

/** «Now» = Tuesday 13 October 2026, 10:00, Rome (the same as the Android RedesignTest). */
class TaskBoardTest {
    private val zone = TimeZone.of("Europe/Rome")
    private val now = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone)
    private fun t(id: String, due: String?, done: Boolean = false, list: String = "L1", assigned: String? = null, parent: String? = null, pos: Long? = null) =
        LocalTask(id, list, id, TaskFields(id, due = due, done = done, assignedTo = assigned, parentUid = parent, position = pos))

    private fun ids(rows: List<BoardRow>) = rows.filterIsInstance<BoardRow.Item>().map { it.task.localId }
    private fun rows(v: BoardView, tasks: List<LocalTask>, me: String? = null, doneToday: Boolean = true) =
        TaskBoard.rows(v, tasks, "L1", now, zone, me, doneToday = doneToday)

    private val tasks = listOf(
        t("late", "2026-10-11"), t("open", "2026-10-13"), t("done", "2026-10-13", done = true),
        t("theirs", "2026-10-13", assigned = "bob"), t("tomorrow", "2026-10-14"), t("far", "2026-12-01"),
        t("earlier", "2026-10-13T08:00:00+02:00"), t("later", "2026-10-13T18:00:00+02:00"), t("nodue", null),
    )

    @Test fun todayHasOverdueThenToday() {
        val r = rows(BoardView.Today, tasks, me = "alice", doneToday = false)
        // «earlier» (08:00) is already past at 10:00: it is overdue; «later» (18:00) is today
        assertEquals(listOf("late", "earlier", "open", "later"), ids(r))
        assertEquals(BoardRow.Header(BoardRow.Kind.OVERDUE), r.first())
    }

    @Test fun todayKeepsWhatWasTickedOff() {
        assertEquals(listOf("late", "earlier", "done", "open", "later"), ids(rows(BoardView.Today, tasks, me = "alice")))
    }

    @Test fun othersJobsAreHiddenFromTodayButNotFromTheList() {
        assertEquals(false, "theirs" in ids(rows(BoardView.Today, tasks, me = "alice")))
        assertEquals(true, "theirs" in ids(rows(BoardView.Today, tasks, me = null)))
        assertEquals(true, "theirs" in ids(rows(BoardView.InList("L1"), tasks, me = "alice")))
    }

    @Test fun upcomingGroupsByDayThenLater() {
        val r = rows(BoardView.Upcoming, tasks)
        assertEquals(listOf("tomorrow", "far"), ids(r))
        assertEquals(BoardRow.Header(BoardRow.Kind.DAY, LocalDate(2026, 10, 14)), r.first())
        assertEquals(BoardRow.Header(BoardRow.Kind.LATER), r.filterIsInstance<BoardRow.Header>().last())
    }

    @Test fun subtasksHangUnderTheirParent() {
        val all = listOf(t("p", null, pos = 1), t("c1", null, parent = "p", pos = 2), t("c2", null, done = true, parent = "p", pos = 3), t("q", null, pos = 4))
        val r = rows(BoardView.InList("L1"), all)
        assertEquals(listOf("p", "c1", "q"), ids(r))   // done ones are hidden unless asked
        val p = r.filterIsInstance<BoardRow.Item>().first()
        assertEquals(2, p.childCount); assertEquals(1, p.childDone)
        assertEquals(1, r.filterIsInstance<BoardRow.Item>()[1].depth)
    }

    @Test fun completedNewestFirst() {
        val a = t("a", null, done = true).let { it.copy(fields = it.fields.copy(completedAt = "2026-10-10T09:00:00Z")) }
        val b = t("b", null, done = true).let { it.copy(fields = it.fields.copy(completedAt = "2026-10-12T09:00:00Z")) }
        assertEquals(listOf("b", "a"), ids(rows(BoardView.Completed, listOf(a, b, t("open", null)))))
    }

    @Test fun inboxIsTheDefaultListAndCountsFollow() {
        val all = listOf(t("x", null), t("y", null, list = "L2"), t("z", "2026-10-13"))
        assertEquals(listOf("z", "x"), ids(rows(BoardView.Inbox, all)))
        val c = TaskBoard.counts(all, "L1", now, zone)
        assertEquals(1, c["today"]); assertEquals(2, c["inbox"]); assertEquals(1, c["list:L2"])
    }

    @Test fun viewKeysRoundTrip() {
        for (v in listOf(BoardView.Today, BoardView.Upcoming, BoardView.Inbox, BoardView.Completed, BoardView.Overdue, BoardView.InList("a b")))
            assertEquals(v, BoardView.of(v.key()))
        assertEquals(BoardView.Today, BoardView.of("zzz"))
    }

    @Test fun todayNestsSubtasksUnderTheirParentWhenBothAreDueToday() {
        val all = listOf(t("p", "2026-10-13"), t("c1", "2026-10-13", parent = "p"), t("c2", "2026-10-13", done = true, parent = "p"), t("solo", "2026-10-13"))
        val items = rows(BoardView.Today, all).filterIsInstance<BoardRow.Item>()
        val order = items.map { it.task.localId }
        assertEquals(order.indexOf("p") + 1, order.indexOf("c1"))
        assertEquals(1, items.first { it.task.localId == "c1" }.depth)
        assertEquals(0, items.first { it.task.localId == "solo" }.depth)
        val p = items.first { it.task.localId == "p" }
        assertEquals(2, p.childCount); assertEquals(1, p.childDone)
    }

    @Test fun aSubtaskWhoseParentIsNotInTheGroupStaysFlat() {
        val all = listOf(t("p", "2026-10-20"), t("c", "2026-10-13", parent = "p"))
        val c = rows(BoardView.Today, all).filterIsInstance<BoardRow.Item>().single()
        assertEquals(0, c.depth)
    }
}

/** Assigned and Label views (SPEC §406). */
class TaskBoardAssignedLabelTest {
    private val zone = TimeZone.of("Europe/Rome")
    private val now = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone)
    private fun t(id: String, assigned: String? = null, labels: List<String> = emptyList(), done: Boolean = false, due: String? = null) =
        LocalTask(id, "L1", id, TaskFields(id, assignedTo = assigned, labels = labels, done = done, due = due))
    private val tasks = listOf(
        t("mine", "alice", due = "2026-10-14"), t("bobs", "bob"), t("free"), t("mineDone", "alice", done = true),
        t("home1", labels = listOf("Home")), t("home2", labels = listOf("home", "x")), t("homeDone", labels = listOf("home"), done = true),
    )
    private fun ids(r: List<BoardRow>) = r.filterIsInstance<BoardRow.Item>().map { it.task.localId }

    @Test fun assignedIsMineAndOpenOnly() {
        assertEquals(listOf("mine"), ids(TaskBoard.rows(BoardView.Assigned, tasks, "L1", now, zone, "alice")))
        assertEquals(emptyList(), ids(TaskBoard.rows(BoardView.Assigned, tasks, "L1", now, zone, null)))
        assertEquals(1, TaskBoard.counts(tasks, "L1", now, zone, "alice")["assigned"])
    }

    @Test fun labelViewIgnoresCaseAndDone() {
        assertEquals(setOf("home1", "home2"), ids(TaskBoard.rows(BoardView.Label("HOME"), tasks, "L1", now, zone)).toSet())
        assertEquals(2, TaskBoard.counts(tasks, "L1", now, zone)["label:home"])
        assertEquals(listOf("Home", "x"), TaskBoard.labels(tasks))
    }

    @Test fun viewKeysRoundTrip() {
        listOf(BoardView.Assigned, BoardView.Label("home"), BoardView.Overdue, BoardView.InList("a:b")).forEach {
            assertEquals(it, BoardView.of(it.key()))
        }
    }
}
