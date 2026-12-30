// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertEquals

class FinanceDatesTest {
    private val months = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    @Test fun anIsoDayReadsAsAPersonWritesIt() {
        assertEquals("24 Dec 2026", FinanceDates.friendly("2026-12-24", months))
        assertEquals("1 Jan 2027", FinanceDates.friendly("2027-01-01T08:30:00Z", months))
    }

    @Test fun whatIsNotADateComesBackAsItCame() {
        assertEquals("", FinanceDates.friendly(null, months))
        assertEquals("", FinanceDates.friendly("  ", months))
        assertEquals("soon", FinanceDates.friendly("soon", months))
        assertEquals("2026-13-01", FinanceDates.friendly("2026-13-01", months))
        assertEquals("2026-12-24", FinanceDates.friendly("2026-12-24", months.take(3)))
    }

    @Test fun aRangeCollapsesToOneDayWhenTheEndsMatch() {
        assertEquals("1 Dec 2026 - 31 Dec 2026", FinanceDates.range("2026-12-01", "2026-12-31", months))
        assertEquals("5 Dec 2026", FinanceDates.range("2026-12-05", "2026-12-05", months))
        assertEquals("5 Dec 2026", FinanceDates.range("2026-12-05", null, months))
    }
}
