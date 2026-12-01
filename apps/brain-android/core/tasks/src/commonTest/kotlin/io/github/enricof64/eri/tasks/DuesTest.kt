// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.domain.Dues
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class DuesTest {
    private val rome = TimeZone.of("Europe/Rome")

    @Test fun aDayIsADay() {
        val d = Dues.parse("2026-10-16", rome)!!
        assertTrue(d.isDay)
        assertEquals(LocalDate(2026, 10, 16), d.date)
        assertEquals("2026-10-16", d.wire())
    }

    @Test fun anOffsetMomentIsShownInThePhonesZone() {
        // 07:30 UTC on 16 Oct is 09:30 in Rome (CEST, +02:00)
        val d = Dues.parse("2026-10-16T07:30:00Z", rome)!!
        assertEquals(LocalTime(9, 30), d.time)
        assertEquals("2026-10-16T09:30:00+02:00", d.wire())
        // the same moment with another offset spelling parses to the same wire form
        assertEquals(d.wire(), Dues.parse("2026-10-16T09:30:00+02:00", rome)!!.wire())
    }

    @Test fun noOffsetMeansThePhonesZone() {
        assertEquals("2026-10-16T18:00:00+02:00", Dues.parse("2026-10-16T18:00:00", rome)!!.wire())
    }

    @Test fun wallClockSurvivesDaylightSaving() {
        // 25 Oct 2026 the clocks go back: a 18:00 due moved a week keeps 18:00, the offset changes
        val d = Dues.parse("2026-10-24T18:00:00+02:00", rome)!!
        assertEquals("2026-10-31T18:00:00+01:00", d.plusDays(7).wire())
    }

    @Test fun utcWireIsZ() {
        assertEquals("2026-10-16T09:30:00Z", Dues.parse("2026-10-16T09:30:00Z", TimeZone.UTC)!!.wire())
    }

    @Test fun garbageIsNull() {
        assertNull(Dues.parse("domani", rome))
        assertNull(Dues.parse("", rome))
        assertNull(Dues.parse(null, rome))
    }

    @Test fun daysInMonth() {
        assertEquals(29, Dues.daysIn(LocalDate(2024, 2, 10)))
        assertEquals(28, Dues.daysIn(LocalDate(2026, 2, 10)))
        assertEquals(31, Dues.daysIn(LocalDate(2026, 12, 1)))
        assertEquals(3, Dues.daysBetween(LocalDate(2026, 10, 13), LocalDate(2026, 10, 16)))
    }
}
