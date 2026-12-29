// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.BankFilter
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class MovementMathTest {
    @Test fun periodsCountBackFromTheAnswersDate() {
        assertEquals("2026-12-01" to "2026-12-10", MovementMath.range(MovementPeriod.MONTH, "2026-12-10"))
        assertEquals("2026-09-10" to "2026-12-10", MovementMath.range(MovementPeriod.QUARTER, "2026-12-10"))
        assertEquals("2026-01-01" to "2026-12-10", MovementMath.range(MovementPeriod.YEAR, "2026-12-10"))
        assertEquals("" to "", MovementMath.range(MovementPeriod.ANY, "2026-12-10"))
    }

    @Test fun aTimestampIsReadByItsDayAndAnUnknownDateMeansNoLimit() {
        assertEquals("2026-12-01" to "2026-12-10", MovementMath.range(MovementPeriod.MONTH, "2026-12-10T08:00:00Z"))
        assertEquals("" to "", MovementMath.range(MovementPeriod.YEAR, ""))
        assertEquals("" to "", MovementMath.range(MovementPeriod.MONTH, "garbage"))
    }

    @Test fun aFilterRemembersWhichPeriodItIs() {
        val f = MovementMath.withPeriod(BankFilter(q = "rent"), MovementPeriod.QUARTER, "2026-12-10")
        assertEquals("rent", f.q)
        assertEquals(MovementPeriod.QUARTER, MovementMath.periodOf(f, "2026-12-10"))
        assertEquals(MovementPeriod.ANY, MovementMath.periodOf(BankFilter(), "2026-12-10"))
        assertEquals(MovementPeriod.ANY, MovementMath.periodOf(BankFilter(from = "2020-01-01", to = "2020-02-01"), "2026-12-10"))
    }

    @Test fun onlyARealNarrowingCountsAsFiltered() {
        assertFalse(MovementMath.isFiltered(BankFilter()))
        assertFalse(MovementMath.isFiltered(BankFilter(q = "  ")))
        assertTrue(MovementMath.isFiltered(BankFilter(direction = "out")))
        assertTrue(MovementMath.isFiltered(BankFilter(category = "food")))
        assertTrue(MovementMath.isFiltered(BankFilter(from = "2026-12-01", to = "2026-12-10")))
    }
}
