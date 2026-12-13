// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class FinanceDatesTest {
    @Test fun epochDayOfKnownDays() {
        assertEquals(0L, FinanceDates.epochDay("1970-01-01"))
        assertEquals(11017L, FinanceDates.epochDay("2000-03-01"))
        assertEquals(20_797L, FinanceDates.epochDay("2026-12-10"))
    }

    @Test fun isoOfIsTheInverse() {
        for (iso in listOf("1970-01-01", "2000-02-29", "2024-12-31", "2026-03-31", "2026-12-10")) {
            assertEquals(iso, FinanceDates.isoOf(FinanceDates.epochDay(iso)!!))
        }
    }

    @Test fun notADateIsNull() {
        assertNull(FinanceDates.epochDay("2026-13-01"))
        assertNull(FinanceDates.epochDay("yesterday"))
        assertNull(FinanceDates.epochDay("2026/12/10"))
    }

    @Test fun daysBetweenNeverGoesNegative() {
        assertEquals(3, FinanceDates.daysBetween("2026-12-07", "2026-12-10"))
        assertEquals(0, FinanceDates.daysBetween("2026-12-10", "2026-12-07"))
        assertEquals(0, FinanceDates.daysBetween("nope", "2026-12-07"))
    }

    @Test fun monthEndKnowsLeapYears() {
        assertEquals("2024-02-29", FinanceDates.monthEnd("2024-02"))
        assertEquals("2026-02-28", FinanceDates.monthEnd("2026-02"))
        assertEquals("2026-04-30", FinanceDates.monthEnd("2026-04"))
        assertEquals("2026-12-31", FinanceDates.monthEnd("2026-12"))
        assertNull(FinanceDates.monthEnd("2026-13"))
        assertNull(FinanceDates.monthEnd(""))
    }

    @Test fun shiftMonthCrossesYears() {
        assertEquals("2025-12", FinanceDates.shiftMonth("2026-01", -1))
        assertEquals("2026-01", FinanceDates.shiftMonth("2025-12", 1))
        assertEquals("2025-08", FinanceDates.shiftMonth("2026-01", -5))
        assertEquals("2024-12", FinanceDates.shiftMonth("2026-12", -24))
        assertEquals("2026-12", FinanceDates.shiftMonth("2026-12", 0))
        assertNull(FinanceDates.shiftMonth("2026-13", 1))
        assertNull(FinanceDates.shiftMonth("", 1))
    }
}
