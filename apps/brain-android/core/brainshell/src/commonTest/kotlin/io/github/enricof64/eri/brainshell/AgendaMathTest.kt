// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.AgendaMath
import io.github.enricof64.eri.brainshell.sections.AgendaView
import io.github.enricof64.eri.brainshell.sections.SectionDates
import io.github.enricof64.eri.shared.model.CalendarEvent
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The common twin of Android's `AgendaMathTest`: ranges, navigation, month grid, multi-day events, week-grid lanes. */
class AgendaMathTest {
    private fun d(iso: String) = SectionDates.epochDay(iso)!!
    private val wed = d("2026-10-14") // a Wednesday

    @Test fun weekdaysAreMondayFirst() {
        assertEquals(2, AgendaMath.weekday(wed))
        assertEquals(3, AgendaMath.weekday(d("1970-01-01")))
        assertEquals(6, AgendaMath.weekday(d("2026-11-15")))
        assertEquals(0, AgendaMath.weekday(d("2026-11-16")))
        assertEquals(d("2026-10-12"), AgendaMath.monday(wed))
    }

    @Test fun rangesAndNavigation() {
        assertEquals(d("2026-10-12") to d("2026-10-19"), AgendaMath.range(AgendaView.WEEK, wed))
        assertEquals(AgendaMath.range(AgendaView.WEEK, wed), AgendaMath.range(AgendaView.DAY, wed))
        assertEquals(wed + 1, AgendaMath.shift(AgendaView.DAY, wed, 1))
        assertEquals(wed - 7, AgendaMath.shift(AgendaView.WEEK, wed, -1))
        assertEquals(d("2026-11-14"), AgendaMath.shift(AgendaView.MONTH, wed, 1))
        assertEquals(d("2026-02-28"), AgendaMath.shift(AgendaView.MONTH, d("2026-01-31"), 1), "the day is clamped")
        assertEquals(d("2025-12-15"), AgendaMath.shift(AgendaView.MONTH, d("2026-01-15"), -1))
    }

    @Test fun monthGridIsMondayFirstWholeWeeks() {
        val cells = AgendaMath.monthCells(wed)
        assertEquals(0, AgendaMath.weekday(cells.first()))
        assertEquals(6, AgendaMath.weekday(cells.last()))
        assertTrue(cells.size % 7 == 0 && cells.size in 35..42, "${cells.size}")
        assertEquals(d("2026-09-28"), cells.first())
        assertEquals(d("2026-11-01"), cells.last())
        assertEquals(28, AgendaMath.monthCells(d("2027-02-10")).size)   // February 2027 starts on a Monday
        assertEquals(AgendaMath.range(AgendaView.MONTH, wed), cells.first() to cells.last() + 1)
    }

    @Test fun multiDayEventsShowOnEveryDay() {
        val allDay = CalendarEvent(uid = "a", summary = "Trip", start = "2026-10-14", end = "2026-10-17", allDay = true)
        assertTrue(AgendaMath.occursOn(allDay, d("2026-10-16")))
        assertFalse(AgendaMath.occursOn(allDay, d("2026-10-17")), "all-day end is exclusive")
        val night = CalendarEvent(uid = "n", summary = "Flight", start = "2026-10-14T22:00:00", end = "2026-10-15T06:00:00")
        assertTrue(AgendaMath.occursOn(night, d("2026-10-15")))
        val toMidnight = CalendarEvent(uid = "m", summary = "Party", start = "2026-10-14T20:00:00", end = "2026-10-15T00:00:00")
        assertFalse(AgendaMath.occursOn(toMidnight, d("2026-10-15")))
    }

    @Test fun timesAreReadWithoutAZoneAndAZoneIsApplied() {
        assertEquals("22:05", AgendaMath.time("2026-10-14T22:05:00"))
        assertEquals("", AgendaMath.time("2026-10-14"))
        val utc = AgendaMath.moment("2026-10-14T10:00:00Z") { kotlinx.datetime.TimeZone.UTC }
        assertEquals(d("2026-10-14"), utc?.day); assertEquals(600, utc?.minute)
        val shifted = AgendaMath.moment("2026-10-14T23:30:00-02:00") { kotlinx.datetime.TimeZone.UTC }
        assertEquals(d("2026-10-15"), shifted?.day); assertEquals(90, shifted?.minute)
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
        assertEquals(8 * 60, by.getValue("early").startMin)
        assertEquals(8 * 60 + AgendaMath.MIN_BLOCK_MIN, by.getValue("early").endMin)
        assertEquals(1.5f, AgendaMath.hoursFromTop(9 * 60 + 30))
        assertTrue(AgendaMath.gridBlocks(listOf(CalendarEvent(uid = "x", start = "2026-10-14", end = "2026-10-15", allDay = true)), wed).isEmpty())
    }

    @Test fun calendarsGetTheirColourClass() {
        assertEquals(AgendaMath.Kind.BIRTHDAY, AgendaMath.kind("Compleanni"))
        assertEquals(AgendaMath.Kind.FAMILY, AgendaMath.kind("Famiglia"))
        assertEquals(AgendaMath.Kind.WORK, AgendaMath.kind("work calendar"))
        assertEquals(AgendaMath.Kind.PERSONAL, AgendaMath.kind(null))
    }

    @Test fun labelsAreCapitalisedAndTheWeekEndsAreMondayAndSunday() {
        assertEquals("Ottobre 2026", AgendaMath.capitalized("ottobre 2026"))
        assertEquals("Mercoledì 14 ottobre", AgendaMath.capitalized("mercoledì 14 ottobre"))
        assertEquals("Wednesday 14 October", AgendaMath.capitalized("Wednesday 14 October"))
        assertEquals("", AgendaMath.capitalized(""))
        assertEquals(Triple(2026, 10, 12) to Triple(2026, 10, 18), AgendaMath.weekEnds(wed))
        assertEquals(Triple(2026, 9, 28) to Triple(2026, 10, 4), AgendaMath.weekEnds(d("2026-10-01")), "a week across two months")
    }
}
