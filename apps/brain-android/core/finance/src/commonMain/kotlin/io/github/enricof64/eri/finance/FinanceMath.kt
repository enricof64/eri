// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

import kotlin.math.pow
import kotlin.math.round

/** One row of an allocation before it is grouped: `(key, label, value)`. */
data class AllocationItem(val key: String, val label: String, val value: Double)

/**
 * The few calculations a client does itself (the rest is the server's): the start of a period chip, a yearly rate for the label
 * under a return, the donut's "top N and other", and the goal's on-track test. They follow `golden_vectors.json` of the contract
 * (tolerance 1e-6), the same file the Python engine and the web client are tested against, so the three cannot drift.
 */
object FinanceMath {
    private const val EPS = 1e-9

    /** Start day of a period chip; `ALL` starts at [firstIso] (or a year ago). Null when [todayIso] is not a date or the code is unknown. */
    fun periodStart(code: String, todayIso: String, firstIso: String? = null): String? {
        val today = FinanceDates.epochDay(todayIso) ?: return null
        return when (code.uppercase()) {
            "1D" -> FinanceDates.isoOf(today - 1)
            "7D" -> FinanceDates.isoOf(today - 7)
            "1M" -> monthBack(todayIso, 1)
            "3M" -> monthBack(todayIso, 3)
            "6M" -> monthBack(todayIso, 6)
            "YTD" -> todayIso.substring(0, 4) + "-01-01"
            "1Y" -> monthBack(todayIso, 12)
            "ALL" -> firstIso ?: monthBack(todayIso, 12)
            else -> null
        }
    }

    /** `n` months back, the day clamped to the end of that month (31 March minus one month is 28 or 29 February). */
    private fun monthBack(iso: String, n: Int): String? {
        val y0 = iso.substring(0, 4).toIntOrNull() ?: return null
        val m0 = iso.substring(5, 7).toIntOrNull() ?: return null
        val d0 = iso.substring(8, 10).toIntOrNull() ?: return null
        var y = y0
        var m = m0 - n
        while (m <= 0) { y -= 1; m += 12 }
        val month = y.toString().padStart(4, '0') + "-" + m.toString().padStart(2, '0')
        val last = FinanceDates.monthEnd(month)?.substring(8, 10)?.toIntOrNull() ?: return null
        return month + "-" + minOf(d0, last).toString().padStart(2, '0')
    }

    /** A return over [days] as a yearly rate; under 30 days it is not meaningful (null). */
    fun annualise(ratio: Double?, days: Int): Double? {
        if (ratio == null || days < 30 || ratio <= -1.0) return null
        return (1.0 + ratio).pow(365.0 / days) - 1.0
    }

    /** Linear test: by today a goal should have covered the share of its time that has passed. Null without a start or a target date. */
    fun onTrack(startIso: String?, targetIso: String?, todayIso: String, progress: Double, tolerance: Double = 0.05): Boolean? {
        val start = startIso?.let { FinanceDates.epochDay(it) } ?: return null
        val target = targetIso?.let { FinanceDates.epochDay(it) } ?: return null
        val today = FinanceDates.epochDay(todayIso) ?: return null
        if (target <= start) return null
        if (today >= target) return progress >= 1.0
        val expected = ((today - start).toDouble() / (target - start).toDouble()).coerceIn(0.0, 1.0)
        return progress + tolerance >= expected
    }

    /**
     * Group items into slices with their share of the total. Values of zero or less are ignored, equal keys are merged, slices beyond
     * [top] fold into `other`; shares sum to 1 (the last slice absorbs the rounding).
     */
    fun foldAllocation(items: List<AllocationItem>, top: Int? = null, otherLabel: String = "Other"): List<AllocationSlice> {
        val order = LinkedHashMap<String, Pair<String, Double>>()
        for (item in items) {
            if (item.value <= EPS) continue
            val cur = order[item.key]
            order[item.key] = if (cur == null) item.label to item.value else cur.first to (cur.second + item.value)
        }
        var rows = order.entries.map { Triple(it.key, it.value.first, it.value.second) }
            .sortedWith(compareBy<Triple<String, String, Double>>({ -it.third }, { it.second }))
        if (top != null && rows.size > top) {
            val tail = rows.drop(top)
            rows = rows.take(top) + Triple("other", otherLabel, tail.sumOf { it.third })
        }
        val total = rows.sumOf { it.third }
        if (total <= EPS) return emptyList()
        val out = rows.map { AllocationSlice(it.first, it.second, round2(it.third), round6(it.third / total)) }.toMutableList()
        val last = out.size - 1
        out[last] = out[last].copy(ratio = round6(1.0 - out.take(last).sumOf { it.ratio }))
        return out
    }

    private fun round2(x: Double) = round(x * 100.0) / 100.0
    private fun round6(x: Double) = round(x * 1_000_000.0) / 1_000_000.0
}
