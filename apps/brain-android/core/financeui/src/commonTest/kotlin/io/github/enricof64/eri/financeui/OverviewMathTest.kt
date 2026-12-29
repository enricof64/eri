// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.AllocationSlice
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class OverviewMathTest {
    private fun slice(key: String, value: Double, ratio: Double) = AllocationSlice(key, key.uppercase(), value, ratio)

    @Test fun fewSlicesAreKeptLargestFirst() {
        val rows = OverviewMath.allocationRows(listOf(slice("a", 10.0, 0.1), slice("b", 90.0, 0.9)), 5, "Other")
        assertEquals(listOf("b", "a"), rows.map { it.key })
        assertTrue(rows.none { it.other })
    }

    @Test fun theSmallestSlicesAreGatheredInOtherRow() {
        val slices = (1..8).map { slice("s$it", it * 10.0, it / 100.0) }
        val rows = OverviewMath.allocationRows(slices, 5, "Other")
        assertEquals(6, rows.size)
        val other = rows.last()
        assertTrue(other.other)
        assertEquals("Other", other.label)
        assertEquals(10.0 + 20.0 + 30.0, other.value)
        assertEquals(60.0 / 360.0, other.ratio, 1e-5)
        assertEquals(listOf("s8", "s7", "s6", "s5", "s4"), rows.take(5).map { it.key })
    }

    @Test fun upToFiveSlicesFitWithoutAnOtherRow() {
        val rows = OverviewMath.allocationRows((1..5).map { slice("s$it", it.toDouble(), 0.2) }, 5, "Other")
        assertEquals(5, rows.size)
        assertFalse(rows.any { it.other })
    }

    @Test fun zeroAndNegativeSlicesAreNotDrawn() {
        val rows = OverviewMath.allocationRows(listOf(slice("a", 0.0, 0.0), slice("b", -5.0, -0.1), slice("c", 5.0, 1.0)), 5, "Other")
        assertEquals(listOf("c"), rows.map { it.key })
        assertTrue(OverviewMath.allocationRows(emptyList(), 5, "Other").isEmpty())
    }

    @Test fun sharesCloseTheRing() {
        val rows = OverviewMath.allocationRows(listOf(slice("a", 1.0, 0.0), slice("b", 3.0, 0.0)), 5, "Other")
        val shares = OverviewMath.shares(rows)
        assertEquals(listOf(0.75f, 0.25f), shares)
        assertEquals(1f, shares.sum(), 1e-6f)
        assertEquals(emptyList(), OverviewMath.shares(emptyList()))
    }

    @Test fun coverageIsReportedOnlyWhenPartial() {
        assertTrue(OverviewMath.partialCoverage(0.85))
        assertFalse(OverviewMath.partialCoverage(1.0))
        assertFalse(OverviewMath.partialCoverage(0.996))
        assertFalse(OverviewMath.partialCoverage(null))
    }
}
