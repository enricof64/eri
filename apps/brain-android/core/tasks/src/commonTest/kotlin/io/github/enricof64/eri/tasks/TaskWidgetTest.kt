// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.TaskWidget
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals

class TaskWidgetTest {
    private val zone = TimeZone.of("Europe/Rome")
    private val now = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone)
    private fun t(id: String, due: String?, done: Boolean = false, list: String = "L1", assigned: String? = null, parent: String? = null, title: String = id) =
        LocalTask(id, list, id, TaskFields(title, due = due, done = done, assignedTo = assigned, parentUid = parent))

    @Test fun todayOverdueFirstWithoutDoneSubtasksOrOthersJobs() {
        val s = TaskWidget.snapshot(
            listOf(
                t("late", "2026-10-11"), t("open", "2026-10-13"), t("done", "2026-10-13", done = true), t("theirs", "2026-10-13", assigned = "bob"),
                t("sub", "2026-10-13", parent = "open"), t("tomorrow", "2026-10-14"), t("later", "2026-10-13T18:00:00+02:00"), t("hid", "2026-10-13", list = "H"),
            ),
            me = "alice", hiddenLists = setOf("H"), now = now, zone = zone,
        )
        assertEquals(listOf("late", "open", "later"), s.rows.map { it.id })
        assertEquals(true, s.rows.first().overdue)
        assertEquals("18:00", s.rows.last().time)
        assertEquals("2026-10-13", s.day)
        assertEquals(3, s.open)
    }

    @Test fun rowsAreCappedButTheCountIsNot() {
        val many = (1..9).map { t("t$it", "2026-10-13", title = "task $it") }
        val s = TaskWidget.snapshot(many, null, emptySet(), now, zone, max = 4)
        assertEquals(4, s.rows.size)
        assertEquals(9, s.open)
    }

    @Test fun longMultilineTitlesAreCut() {
        val s = TaskWidget.snapshot(listOf(t("a", "2026-10-13", title = "x\ny".repeat(100))), null, emptySet(), now, zone)
        assertEquals(false, '\n' in s.rows.single().title)
        assertEquals(true, s.rows.single().title.length <= 80)
    }
}
