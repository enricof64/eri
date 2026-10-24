package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.ui.NoteGroups
import io.github.enricof64.eri.notes.ui.NoteGroups.Period
import java.time.DayOfWeek
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.Locale
import kotlin.test.Test
import kotlin.test.assertEquals

class NoteGroupsTest {
    private val zone = ZoneId.of("Europe/Rome")
    private fun at(y: Int, m: Int, d: Int, h: Int = 12) = LocalDateTime.of(y, m, d, h, 0).atZone(zone).toEpochSecond()
    private fun note(id: String, t: Long) = LocalNote(id, title = id, content = id, modified = t)

    @Test fun thisWeekThenMonths() {
        // Wednesday 14 Oct 2026; the week starts on Monday 12
        val now = at(2026, 10, 14)
        val notes = listOf(
            note("today", at(2026, 10, 14)), note("monday", at(2026, 10, 12, 0)),
            note("sunday", at(2026, 10, 11)), note("oct1", at(2026, 10, 1)),
            note("sep", at(2026, 9, 9)), note("old", at(2025, 12, 3)),
        )
        val g = NoteGroups.group(notes, now, zone, DayOfWeek.MONDAY)
        assertEquals(listOf(Period.ThisWeek, Period.Month(2026, 10), Period.Month(2026, 9), Period.Month(2025, 12)), g.map { it.period })
        assertEquals(listOf("today", "monday"), g[0].notes.map { it.localId })
        assertEquals(listOf("sunday", "oct1"), g[1].notes.map { it.localId })
        // a Sunday-first locale puts Sunday 11 in this week
        assertEquals(Period.ThisWeek, NoteGroups.group(notes, now, zone, DayOfWeek.SUNDAY)[0].period)
        assertEquals(3, NoteGroups.group(notes, now, zone, DayOfWeek.SUNDAY)[0].notes.size)
    }

    @Test fun labels() {
        assertEquals("OTTOBRE", NoteGroups.monthLabel(Period.Month(2026, 10), 2026, Locale.ITALIAN))
        assertEquals("DICEMBRE 2025", NoteGroups.monthLabel(Period.Month(2025, 12), 2026, Locale.ITALIAN))
        assertEquals(3, NoteGroups.daysAgo(at(2026, 10, 11, 23), at(2026, 10, 14, 1), zone))
    }
}
