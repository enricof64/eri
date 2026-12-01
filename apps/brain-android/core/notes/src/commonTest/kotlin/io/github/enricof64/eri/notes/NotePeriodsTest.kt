// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.ui.NotePeriods
import io.github.enricof64.eri.notes.ui.UtcNoteDates
import kotlin.test.Test
import kotlin.test.assertEquals

class NotePeriodsTest {
    // 2026-11-13 (a Friday) 10:00 UTC
    private val now = 1_794_564_000L
    private fun note(id: String, ago: Long) = LocalNote(localId = id, title = id, content = id, modified = now - ago)

    @Test fun weekStartIsMonday() {
        // Monday 2026-11-09 00:00 UTC
        assertEquals(1_794_182_400L, UtcNoteDates.weekStart(now))
    }

    @Test fun groupsThisWeekThenMonths() {
        val g = NotePeriods.group(listOf(note("a", 3_600), note("b", 40L * 86_400), note("c", 45L * 86_400), note("d", 400L * 86_400)), now, UtcNoteDates)
        assertEquals(NotePeriods.Period.ThisWeek, g[0].period)
        assertEquals(listOf("b"), g[1].notes.map { it.localId })
        assertEquals(4, g.size)
        assertEquals("OCTOBER", NotePeriods.monthLabel(g[1].period as NotePeriods.Period.Month, 2026, UtcNoteDates))
    }

    @Test fun cardDate() {
        assertEquals("2 h ago", NotePeriods.cardDate(now - 7_200, now, UtcNoteDates, "now"))
        assertEquals("1 Jan", NotePeriods.cardDate(1_767_225_600L, now, UtcNoteDates, "now"))
    }

    @Test fun anEditJustNowReadsNowEvenWithAClockSkew() {
        assertEquals("now", NotePeriods.cardDate(now, now, UtcNoteDates, "now"))
        assertEquals("now", NotePeriods.cardDate(now - 59, now, UtcNoteDates, "now"))
        assertEquals("now", NotePeriods.cardDate(now + 5, now, UtcNoteDates, "now"))   // modified a few seconds «in the future»
        assertEquals("1 min ago", NotePeriods.cardDate(now - 60, now, UtcNoteDates, "now"))
    }
}
