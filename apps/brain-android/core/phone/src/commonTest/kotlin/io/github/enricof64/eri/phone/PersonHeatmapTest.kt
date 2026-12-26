// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.PersonHeatmap
import kotlinx.datetime.LocalDate
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** CRM C2 heatmap grid. Fictional data only. */
class PersonHeatmapTest {
    private val days = listOf(
        PersonHeatmap.Day("2026-03-02", mapOf("call" to 1, "note" to 2), 3),
        PersonHeatmap.Day("2026-03-10", mapOf("meeting" to 1), 9),
        PersonHeatmap.Day("not-a-day", mapOf("call" to 1), 4),
    )

    @Test fun gridIsMondayFirstWithNullsOutsideTheYear() {
        val g = PersonHeatmap.yearGrid(2026, days)          // 1 Jan 2026 is a Thursday
        assertEquals(7, g.weeks[0].size)
        assertNull(g.weeks[0][0])
        assertEquals(LocalDate(2026, 1, 1), g.weeks[0][3]?.day)
        assertEquals(365, g.weeks.flatten().filterNotNull().size)
        assertEquals(366, PersonHeatmap.yearGrid(2028, emptyList()).weeks.flatten().filterNotNull().size)
    }

    @Test fun cellsCarryTotalsAndAClampedLevel() {
        val cells = PersonHeatmap.yearGrid(2026, days).weeks.flatten().filterNotNull().associateBy { it.day }
        assertEquals(3, cells.getValue(LocalDate(2026, 3, 2)).total)
        assertEquals(3, cells.getValue(LocalDate(2026, 3, 2)).level)
        assertEquals(4, cells.getValue(LocalDate(2026, 3, 10)).level)
        assertEquals(0, cells.getValue(LocalDate(2026, 3, 3)).level)
    }

    @Test fun focusMovesByDayOrWeekAndNeverLeavesTheYear() {
        assertEquals(LocalDate(2026, 3, 17), PersonHeatmap.move(LocalDate(2026, 3, 10), 7, 2026))
        assertEquals(LocalDate(2026, 3, 9), PersonHeatmap.move(LocalDate(2026, 3, 10), -1, 2026))
        assertEquals(LocalDate(2026, 1, 3), PersonHeatmap.move(LocalDate(2026, 1, 3), -7, 2026))
    }

    @Test fun kindQueryKeepsTheCanonicalOrderAndDropsUnknownKinds() {
        assertEquals("call,note", PersonHeatmap.kindQuery(setOf("note", "call", "zzz")))
        assertEquals("", PersonHeatmap.kindQuery(emptySet()))
    }

    @Test fun dotsSeparateEventsFromInteractions() {
        assertTrue(PersonHeatmap.dots(mapOf("meeting" to 1)).event)
        assertTrue(!PersonHeatmap.dots(mapOf("meeting" to 1)).interaction)
        assertTrue(PersonHeatmap.dots(mapOf("call" to 1, "event" to 1)).let { it.event && it.interaction })
        assertTrue(!PersonHeatmap.dots(mapOf("call" to 0)).interaction)
    }
}
