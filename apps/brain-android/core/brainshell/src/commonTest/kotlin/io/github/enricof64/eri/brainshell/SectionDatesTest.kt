// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.SectionDates
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class SectionDatesTest {
    @Test fun addsDaysAcrossMonthsYearsAndLeapDays() {
        assertEquals("2026-11-30", SectionDates.plusDays("2026-11-16", 14))
        assertEquals("2026-12-02", SectionDates.plusDays("2026-11-16", 16))
        assertEquals("2027-01-01", SectionDates.plusDays("2026-12-31", 1))
        assertEquals("2028-02-29", SectionDates.plusDays("2028-02-28", 1))
        assertEquals("2027-03-01", SectionDates.plusDays("2027-02-28", 1))
        assertEquals("2026-11-15", SectionDates.plusDays("2026-11-16", -1))
        assertEquals("2025-12-31", SectionDates.plusDays("2026-01-01", -1))
        assertNull(SectionDates.plusDays("not a date", 1))
    }

    @Test fun utcDateFromEpochSeconds() {
        assertEquals("1970-01-01", SectionDates.utcDate(0))
        assertEquals("1969-12-31", SectionDates.utcDate(-1))
        assertEquals("2026-11-16", SectionDates.utcDate(20_773L * 86_400))
        assertEquals("2026-11-16", SectionDates.utcDate(20_773L * 86_400 + 86_399))
        assertEquals("2026-11-17", SectionDates.utcDate(20_774L * 86_400))
    }

    @Test fun timeOfAnIsoDateTime() {
        assertEquals("10:30", SectionDates.time("2026-11-16T10:30:00"))
        assertEquals("08:05", SectionDates.time("2026-11-16 08:05"))
        assertNull(SectionDates.time("2026-11-16"))
        assertNull(SectionDates.time("2026-11-16T25:00:00"))
    }
}
