// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

/** ISO-day arithmetic without a date library (the contract only needs whole days). */
object FinanceDates {
    /** Days since 1970-01-01 of a `YYYY-MM-DD` (null when it is not a date). Howard Hinnant's civil-from-days, inverted. */
    fun epochDay(iso: String): Long? {
        if (iso.length < 10 || iso[4] != '-' || iso[7] != '-') return null
        val y = iso.substring(0, 4).toIntOrNull() ?: return null
        val m = iso.substring(5, 7).toIntOrNull() ?: return null
        val d = iso.substring(8, 10).toIntOrNull() ?: return null
        if (m !in 1..12 || d !in 1..31) return null
        val yy = if (m <= 2) y - 1 else y
        val era = (if (yy >= 0) yy else yy - 399) / 400
        val yoe = yy - era * 400
        val doy = (153 * (m + (if (m > 2) -3 else 9)) + 2) / 5 + d - 1
        val doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146097L + doe - 719468L
    }

    /** The `YYYY-MM-DD` of a day number (the inverse of [epochDay]). */
    fun isoOf(epochDay: Long): String {
        val z = epochDay + 719468L
        val era = (if (z >= 0) z else z - 146096) / 146097
        val doe = (z - era * 146097).toInt()
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = doy - (153 * mp + 2) / 5 + 1
        val m = if (mp < 10) mp + 3 else mp - 9
        val y = (yoe + era * 400).toInt() + if (m <= 2) 1 else 0
        return y.toString().padStart(4, '0') + "-" + m.toString().padStart(2, '0') + "-" + d.toString().padStart(2, '0')
    }

    /** Whole days from [fromIso] to [toIso] (0 when either is not a date, never negative). */
    fun daysBetween(fromIso: String, toIso: String): Int {
        val a = epochDay(fromIso) ?: return 0
        val b = epochDay(toIso) ?: return 0
        return (b - a).coerceAtLeast(0L).toInt()
    }

    /** The last day (`YYYY-MM-DD`) of a `YYYY-MM` month, or null when it is not a month. */
    fun monthEnd(month: String): String? {
        if (month.length != 7 || month[4] != '-') return null
        val y = month.substring(0, 4).toIntOrNull() ?: return null
        val m = month.substring(5, 7).toIntOrNull() ?: return null
        if (m !in 1..12) return null
        val leap = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0
        val last = when (m) {
            2 -> if (leap) 29 else 28
            4, 6, 9, 11 -> 30
            else -> 31
        }
        return month + "-" + last.toString().padStart(2, '0')
    }

    /** The month [delta] months from [month] (`YYYY-MM`), or null when [month] is not a month. `shiftMonth("2026-01", -1)` is `2025-12`. */
    fun shiftMonth(month: String, delta: Int): String? {
        if (month.length != 7 || month[4] != '-') return null
        val y = month.substring(0, 4).toIntOrNull() ?: return null
        val m = month.substring(5, 7).toIntOrNull() ?: return null
        if (m !in 1..12) return null
        val index = y * 12 + (m - 1) + delta
        val ny = index.floorDiv(12)
        val nm = index.mod(12) + 1
        return ny.toString().padStart(4, '0') + "-" + nm.toString().padStart(2, '0')
    }

    const val DAY_MS: Long = 86_400_000L
}
