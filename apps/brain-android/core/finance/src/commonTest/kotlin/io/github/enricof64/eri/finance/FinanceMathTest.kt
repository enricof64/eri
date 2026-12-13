// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** A few vectors of `golden_vectors.json` inline (the whole file is read by FinanceContractFilesTest on the JVM). */
class FinanceMathTest {
    private fun near(a: Double?, b: Double?) {
        if (a == null || b == null) assertEquals(a, b) else assertTrue(abs(a - b) < 1e-6, "$a vs $b")
    }

    @Test fun periodStartClampsToTheEndOfTheMonth() {
        assertEquals("2026-03-30", FinanceMath.periodStart("1D", "2026-03-31"))
        assertEquals("2026-03-24", FinanceMath.periodStart("7D", "2026-03-31"))
        assertEquals("2026-02-28", FinanceMath.periodStart("1M", "2026-03-31"))
        assertEquals("2025-12-31", FinanceMath.periodStart("3M", "2026-03-31"))
        assertEquals("2025-09-30", FinanceMath.periodStart("6M", "2026-03-31"))
        assertEquals("2026-01-01", FinanceMath.periodStart("YTD", "2026-03-31"))
        assertEquals("2025-03-31", FinanceMath.periodStart("1Y", "2026-03-31"))
        assertEquals("2024-02-29", FinanceMath.periodStart("1M", "2024-03-31"))
        assertEquals("2026-02-28", FinanceMath.periodStart("3M", "2026-05-31"))
    }

    @Test fun allStartsAtTheFirstDayOrAYearAgo() {
        assertEquals("2024-06-01", FinanceMath.periodStart("ALL", "2026-03-31", "2024-06-01"))
        assertEquals("2025-03-31", FinanceMath.periodStart("ALL", "2026-03-31"))
        assertNull(FinanceMath.periodStart("2W", "2026-03-31"))
        assertNull(FinanceMath.periodStart("1M", "not a date"))
    }

    @Test fun annualiseNeedsThirtyDays() {
        near(-0.005013, FinanceMath.annualise(-0.01, 730))
        assertNull(FinanceMath.annualise(0.01, 20))
        assertNull(FinanceMath.annualise(-1.0, 365))
        assertNull(FinanceMath.annualise(null, 365))
    }

    @Test fun onTrackIsALinearTest() {
        assertEquals(true, FinanceMath.onTrack("2025-01-01", "2026-01-01", "2025-07-02", 0.5))
        assertEquals(false, FinanceMath.onTrack("2025-01-01", "2026-01-01", "2025-07-02", 0.2))
        assertNull(FinanceMath.onTrack(null, "2026-01-01", "2025-07-02", 0.9))
        assertEquals(true, FinanceMath.onTrack("2025-01-01", "2025-12-31", "2026-02-01", 1.0))
        assertEquals(false, FinanceMath.onTrack("2025-01-01", "2025-12-31", "2026-02-01", 0.99))
    }

    @Test fun allocationIgnoresZeroAndFoldsTheTail() {
        val items = listOf(AllocationItem("A", "Alpha", 600.0), AllocationItem("B", "Beta", 300.0),
            AllocationItem("C", "Gamma", 60.0), AllocationItem("D", "Delta", 40.0), AllocationItem("E", "Eps", -5.0))
        val all = FinanceMath.foldAllocation(items)
        assertEquals(listOf("A", "B", "C", "D"), all.map { it.key })
        val folded = FinanceMath.foldAllocation(items, top = 2)
        assertEquals(listOf("A", "B", "other"), folded.map { it.key })
        assertEquals(100.0, folded.last().value)
        near(0.1, folded.last().ratio)
        near(1.0, folded.sumOf { it.ratio })
    }

    @Test fun allocationMergesEqualKeys() {
        val s = FinanceMath.foldAllocation(listOf(AllocationItem("A", "Alpha", 100.0), AllocationItem("A", "Alpha", 100.0), AllocationItem("B", "Beta", 200.0)))
        assertEquals(2, s.size)
        near(0.5, s[0].ratio)
        assertEquals(0, FinanceMath.foldAllocation(listOf(AllocationItem("Z", "Zero", 0.0))).size)
    }
}
