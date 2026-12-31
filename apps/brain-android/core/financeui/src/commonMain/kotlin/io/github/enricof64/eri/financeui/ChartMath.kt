// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.round

/** The arithmetic behind the Canvas charts, pure so the tests pin it (no UI types, no logging of amounts). */
internal object ChartMath {
    /** The smallest "round" number (1, 2, 2.5, 5 times a power of ten) at or above [v]; 1.0 for a value that is zero or less. */
    fun niceCeil(v: Double): Double {
        if (!(v > 0.0)) return 1.0
        val p = 10.0.pow(floor(log10(v)))
        val f = v / p
        val step = when {
            f <= 1.0 -> 1.0
            f <= 2.0 -> 2.0
            f <= 2.5 -> 2.5
            f <= 5.0 -> 5.0
            else -> 10.0
        }
        return step * p
    }

    /** [v] as a 0..1 fraction of [ceil] (a non-positive ceiling gives 0); a bar never exceeds the plot. */
    fun fraction(v: Double, ceil: Double): Float = if (ceil <= 0.0 || v.isNaN()) 0f else (v / ceil).coerceIn(0.0, 1.0).toFloat()

    /** Heights 0..1 of a line chart: min..max stretched to the plot; a flat series sits in the middle, never at the floor. */
    fun lineRatios(values: List<Double>): List<Float> {
        if (values.isEmpty()) return emptyList()
        val lo = values.min()
        val hi = values.max()
        if (hi - lo < 1e-9) return values.map { 0.5f }
        return values.map { ((it - lo) / (hi - lo)).toFloat() }
    }

    /**
     * [lineRatios] unless amounts are [hidden]: then every point sits at the middle, whatever the values, so the shape (a rise, a dip,
     * a peak) cannot be read off the picture. The same neutral line is drawn for any series of the same length.
     */
    fun lineRatios(values: List<Double>, hidden: Boolean): List<Float> =
        if (hidden) values.map { 0.5f } else lineRatios(values)

    /** Heights 0..1 of bars on one scale; with amounts [hidden] every bar has the same neutral height ([HIDDEN_BAR]), so their sizes say nothing. */
    fun barFractions(values: List<Double>, ceil: Double, hidden: Boolean): List<Float> =
        values.map { if (hidden) HIDDEN_BAR else fraction(it, ceil) }

    /** The neutral bar height drawn instead of a real one while amounts are hidden. */
    const val HIDDEN_BAR = 0.4f

    /** `2026-12` → `Dec 2026` with the localised [names] (12 short month names); an unparsable value is returned as it came. */
    fun monthLabel(month: String, names: List<String>): String {
        if (month.length < 7 || month[4] != '-' || names.size != 12) return month
        val m = month.substring(5, 7).toIntOrNull() ?: return month
        if (m !in 1..12) return month
        return names[m - 1] + " " + month.substring(0, 4)
    }

    /** A ratio as a percentage with at most one decimal (`0.052` → `5.2%`, `0.32` → `32%`), decimal separator of the language. */
    fun percent(ratio: Double, style: NumberStyle): String {
        val tenths = round(abs(ratio) * 1000.0).toLong()
        val whole = tenths / 10
        val frac = tenths % 10
        val body = FinanceFormat.number(whole.toDouble(), style.copy(hidden = false)) + (if (frac == 0L) "" else style.decimal + frac) + "%"
        return if (ratio < 0 && tenths != 0L) FinanceFormat.MINUS + body else body
    }

    /** The share of a bar in a list: the largest item fills the row, the others are relative to it. */
    fun relativeWidths(values: List<Double>): List<Float> {
        val hi = values.maxOrNull() ?: return emptyList()
        return values.map { fraction(it, hi) }
    }
}
