// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.AllocationItem
import io.github.enricof64.eri.finance.AllocationSlice
import io.github.enricof64.eri.finance.FinanceMath

/** One row of the allocation list; [other] is the row that gathers the smallest slices. */
internal data class AllocationRow(val key: String, val label: String, val value: Double, val ratio: Double, val other: Boolean = false)

/** The pure part of the Overview cards (pinned by tests): which allocation rows are shown and how the donut is cut. */
internal object OverviewMath {
    /**
     * The [max] largest positive slices; whatever is left is gathered in one «other» row ([otherLabel]) so the donut never has more than
     * [max] + 1 colours. The folding is the contract's own ([FinanceMath.foldAllocation], tested against the golden vectors); slices that are zero
     * or negative are not drawn (a ring cannot show them).
     */
    fun allocationRows(slices: List<AllocationSlice>, max: Int, otherLabel: String): List<AllocationRow> {
        val have = slices.filter { it.value > 0.0 }
        val folded = FinanceMath.foldAllocation(have.map { AllocationItem(it.key, it.label, it.value) }, top = max, otherLabel = otherLabel)
        val gathered = have.size > max
        return folded.mapIndexed { i, s -> AllocationRow(s.key, s.label, s.value, s.ratio, other = gathered && i == folded.lastIndex) }
    }

    /** The share of each row of the whole ring, 0..1, so the arcs always close: shares are taken from the values, not from the server's rounded ratios. */
    fun shares(rows: List<AllocationRow>): List<Float> {
        val total = rows.sumOf { it.value }
        if (total <= 0.0) return rows.map { 0f }
        return rows.map { (it.value / total).toFloat() }
    }

    /** True when the slices could only be classified for part of the money (below 99.5 %): the screen says how much. */
    fun partialCoverage(coverage: Double?): Boolean = coverage != null && coverage < 0.995
}
