package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.ShopItem
import io.github.enricof64.eri.tasks.data.ShopLabel
import io.github.enricof64.eri.tasks.data.Shopping
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.ListAccent
import io.github.enricof64.eri.tasks.domain.ListAccents
import io.github.enricof64.eri.tasks.domain.QuickAddParser
import io.github.enricof64.eri.tasks.domain.Row
import io.github.enricof64.eri.tasks.domain.TaskView
import io.github.enricof64.eri.tasks.domain.TaskViews
import java.time.ZoneId
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** The pure logic behind the redesign v1 screens. «Now» = Tuesday 13 October 2026, 10:00, Rome. */
class RedesignTest {
    private val zone = ZoneId.of("Europe/Rome")
    private val now = ZonedDateTime.of(2026, 10, 13, 10, 0, 0, 0, zone)
    private val lists = listOf(LocalList("L1", "Personali"))
    private fun t(id: String, due: String?, done: Boolean = false, list: String = "L1", assigned: String? = null) =
        LocalTask(id, list, id, TaskFields(id, due = due, done = done, assignedTo = assigned))

    @Test fun bareBangAndUrgenteMeanHighPriority() {
        val q = QuickAddParser.parse("pagare affitto domani alle 9 #famiglia !", now, listOf("Famiglia"))
        assertEquals("Pagare affitto", q.title)
        assertEquals(3, q.priority)
        assertEquals("Famiglia", q.listName)
        assertEquals(3, QuickAddParser.parse("chiamare il medico urgente", now).priority)
        assertEquals("Chiamare il medico", QuickAddParser.parse("chiamare il medico urgente", now).title)
        // the levels with words keep their meaning; «!!» is still medium
        assertEquals(1, QuickAddParser.parse("x !bassa", now).priority)
        assertEquals(2, QuickAddParser.parse("x !!", now).priority)
        assertEquals("X", QuickAddParser.parse("x !!", now).title)
        assertEquals(3, QuickAddParser.parse("x !!!", now).priority)
        assertEquals(0, QuickAddParser.parse("Ciao!", now).priority)
    }

    @Test fun todayKeepsWhatWasTickedOffTodayAndCountsProgress() {
        val tasks = listOf(
            t("late", "2026-10-11"), t("open", "2026-10-13"), t("done", "2026-10-13", done = true),
            t("theirs", "2026-10-13", assigned = "bob"), t("tomorrow", "2026-10-14"),
        )
        val ids = { rows: List<Row> -> rows.filterIsInstance<Row.Item>().map { it.task.localId } }
        assertEquals(listOf("late", "open"), ids(TaskViews.rows(TaskView.Today, tasks, lists, "L1", emptySet(), now, me = "alice")))
        assertEquals(listOf("late", "done", "open"),
            ids(TaskViews.rows(TaskView.Today, tasks, lists, "L1", emptySet(), now, me = "alice", doneToday = true)))
        assertEquals(1 to 2, TaskViews.todayProgress(tasks, emptySet(), now, me = "alice"))
        assertEquals(2, TaskViews.lateDays(tasks[0], now))
        assertEquals(0, TaskViews.lateDays(tasks[1], now))
        val counts = TaskViews.counts(tasks, "L1", emptySet(), now, "alice")
        assertEquals(1, counts["upcoming"]); assertEquals(1, counts["completed"])
    }

    @Test fun listDotsAreDataColours() {
        assertEquals(ListAccent.AQUA, ListAccents.of("#0082C9", "Famiglia"))        // a known name wins over Nextcloud's blue
        assertEquals(ListAccent.AQUA, ListAccents.of(null, "Family Calendar"))
        assertEquals(ListAccent.LILAC, ListAccents.of(null, "Lavoro"))
        assertEquals(ListAccent.AMBER, ListAccents.of(null, "Personali"))
        assertEquals(ListAccent.NEUTRAL, ListAccents.of(null, "Promemoria"))
        assertEquals(ListAccent.ROSE, ListAccents.of("#E53935", "Viaggi"))
        assertEquals(ListAccent.AMBER, ListAccents.of("#FB8C00", "Viaggi"))
        assertEquals(ListAccent.AQUA, ListAccents.of("#43A047", "Viaggi"))
        assertEquals(ListAccent.LILAC, ListAccents.of("#1E88E5", "Viaggi"))
        assertEquals(ListAccent.NEUTRAL, ListAccents.of("#757575", "Viaggi"))
        assertNull(ListAccents.fromHex("blue"))
        assertEquals(ListAccents.of(null, "Viaggi"), ListAccents.of(null, "viaggi"))   // stable, case-insensitive
    }

    @Test fun aislesKeepPickedItemsInPlace() {
        val frigo = ShopLabel("f", "Frigo", position = 2)
        val frutta = ShopLabel("v", "Frutta e verdura", position = 1)
        val items = listOf(
            ShopItem("1", "Latte", label = frigo, position = 1), ShopItem("2", "Yogurt", label = frigo, checked = true, position = 0),
            ShopItem("3", "Mele", label = frutta), ShopItem("4", "Pile"),
        )
        val g = Shopping.aisles(items)
        assertEquals(listOf("Frutta e verdura", "Frigo", null), g.map { it.name })
        assertEquals(listOf("Yogurt", "Latte"), g[1].items.map { it.text })
        assertEquals(Shopping.NO_LABEL, g[2].key)
    }
}
