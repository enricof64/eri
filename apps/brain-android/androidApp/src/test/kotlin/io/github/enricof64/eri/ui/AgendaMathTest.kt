package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.ui.sections.AgendaMath
import io.github.enricof64.eri.ui.sections.AgendaView
import io.github.enricof64.eri.ui.sections.memoryCategoryColor
import io.github.enricof64.eri.ui.theme.DarkPalette
import java.time.DayOfWeek
import java.time.LocalDate
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Phase 3: Agenda's ranges, navigation, month grid, multi-day events and the week grid lanes. */
class AgendaMathTest {
    private val wed = LocalDate.of(2026, 10, 14) // a Wednesday
    private var savedLocale: java.util.Locale = java.util.Locale.getDefault()

    @BeforeTest fun italian() { savedLocale = java.util.Locale.getDefault(); java.util.Locale.setDefault(java.util.Locale.ITALIAN) }
    @AfterTest fun restore() { java.util.Locale.setDefault(savedLocale) }

    @Test fun rangesAndNavigation() {
        assertEquals(LocalDate.of(2026, 10, 12) to LocalDate.of(2026, 10, 19), AgendaMath.range(AgendaView.WEEK, wed))
        assertEquals(AgendaMath.range(AgendaView.WEEK, wed), AgendaMath.range(AgendaView.DAY, wed))
        assertEquals(wed.plusDays(1), AgendaMath.shift(AgendaView.DAY, wed, 1))
        assertEquals(wed.minusWeeks(1), AgendaMath.shift(AgendaView.WEEK, wed, -1))
        assertEquals(LocalDate.of(2026, 11, 14), AgendaMath.shift(AgendaView.MONTH, wed, 1))
        assertEquals("12 ott – 18 ott", AgendaMath.rangeLabel(AgendaView.WEEK, wed))
        assertEquals("Ottobre 2026", AgendaMath.rangeLabel(AgendaView.MONTH, wed))
    }

    @Test fun monthGridIsMondayFirstWholeWeeks() {
        val cells = AgendaMath.monthCells(wed)
        assertEquals(DayOfWeek.MONDAY, cells.first().dayOfWeek)
        assertEquals(DayOfWeek.SUNDAY, cells.last().dayOfWeek)
        assertTrue(cells.size % 7 == 0 && cells.size in 35..42, "${cells.size}")
        assertEquals(LocalDate.of(2026, 9, 28), cells.first())
        assertEquals(LocalDate.of(2026, 11, 1), cells.last())
        // February 2027 starts on Monday: exactly 4 weeks
        assertEquals(28, AgendaMath.monthCells(LocalDate.of(2027, 2, 10)).size)
        assertEquals(AgendaMath.range(AgendaView.MONTH, wed), cells.first() to cells.last().plusDays(1))
    }

    @Test fun multiDayEventsShowOnEveryDay() {
        val allDay = CalendarEvent(uid = "a", summary = "Ferie", start = "2026-10-14", end = "2026-10-17", allDay = true)
        assertTrue(AgendaMath.occursOn(allDay, LocalDate.of(2026, 10, 16)))
        assertFalse(AgendaMath.occursOn(allDay, LocalDate.of(2026, 10, 17)), "all-day end is exclusive")
        val night = CalendarEvent(uid = "n", summary = "Volo", start = "2026-10-14T22:00:00", end = "2026-10-15T06:00:00")
        assertTrue(AgendaMath.occursOn(night, LocalDate.of(2026, 10, 15)))
        val toMidnight = CalendarEvent(uid = "m", summary = "Festa", start = "2026-10-14T20:00:00", end = "2026-10-15T00:00:00")
        assertFalse(AgendaMath.occursOn(toMidnight, LocalDate.of(2026, 10, 15)))
        assertEquals("all day", AgendaMath.timeLabel(allDay, "all day"))
        assertEquals("22:00–06:00", AgendaMath.timeLabel(night, "all day"))
    }

    @Test fun weekGridClampsAndSplitsOverlaps() {
        fun e(id: String, from: String, to: String) = CalendarEvent(uid = id, summary = id, start = "2026-10-14T$from:00", end = "2026-10-14T$to:00")
        val blocks = AgendaMath.gridBlocks(listOf(e("a", "09:00", "10:00"), e("b", "09:30", "11:00"), e("c", "10:00", "10:30"), e("d", "13:00", "14:00"), e("early", "06:00", "07:00")), wed)
        val by = blocks.associateBy { it.event.uid }
        assertEquals(2, by.getValue("a").lanes)
        assertEquals(0, by.getValue("a").lane)
        assertEquals(1, by.getValue("b").lane)
        assertEquals(0, by.getValue("c").lane, "c reuses a's lane once a ended")
        assertEquals(1, by.getValue("d").lanes, "a separate cluster")
        // before 08:00: clamped to the top with the minimum height
        assertEquals(8 * 60, by.getValue("early").startMin)
        assertEquals(8 * 60 + AgendaMath.MIN_BLOCK_MIN, by.getValue("early").endMin)
        assertEquals(1.5f, AgendaMath.hoursFromTop(9 * 60 + 30))
        // all-day events are not in the grid
        assertTrue(AgendaMath.gridBlocks(listOf(CalendarEvent(uid = "x", start = "2026-10-14", end = "2026-10-15", allDay = true)), wed).isEmpty())
    }

    @Test fun memoryCategoriesGetDataColours() {
        assertEquals(DarkPalette.rose, memoryCategoryColor("health", DarkPalette))
        assertEquals(DarkPalette.aqua, memoryCategoryColor("homelab", DarkPalette))
        assertEquals(DarkPalette.t3, memoryCategoryColor("misc", DarkPalette))
        assertEquals(DarkPalette.t3, memoryCategoryColor(null, DarkPalette))
    }
}
