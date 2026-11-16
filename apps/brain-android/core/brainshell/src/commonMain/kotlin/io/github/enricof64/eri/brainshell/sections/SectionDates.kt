package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.today.DateParts
import io.github.enricof64.eri.today.TodayRules

/** Calendar arithmetic on `YYYY-MM-DD` strings: no clock, no time zone (the caller says what «today» is). */
object SectionDates {
    /** Days since 1970-01-01 (Howard Hinnant's algorithm). */
    private fun toDays(y: Int, m: Int, d: Int): Long {
        val yy = if (m <= 2) y - 1 else y
        val era = (if (yy >= 0) yy else yy - 399) / 400
        val yoe = yy - era * 400
        val doy = (153 * (m + (if (m > 2) -3 else 9)) + 2) / 5 + d - 1
        val doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146097L + doe - 719468L
    }

    private fun fromDays(days: Long): Triple<Int, Int, Int> {
        val z = days + 719468L
        val era = (if (z >= 0) z else z - 146096) / 146097
        val doe = (z - era * 146097).toInt()
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = doy - (153 * mp + 2) / 5 + 1
        val m = if (mp < 10) mp + 3 else mp - 9
        val y = (yoe + era * 400).toInt() + if (m <= 2) 1 else 0
        return Triple(y, m, d)
    }

    fun iso(y: Int, m: Int, d: Int): String = "${y.toString().padStart(4, '0')}-${m.toString().padStart(2, '0')}-${d.toString().padStart(2, '0')}"

    /** The date [n] days after [iso] (negative = before); null when [iso] is not a date. */
    fun plusDays(iso: String, n: Int): String? {
        val p = TodayRules.dateParts(iso) ?: return null
        val (y, m, d) = fromDays(toDays(p.year, p.month, p.day) + n)
        return iso(y, m, d)
    }

    /** `YYYY-MM-DD` for epoch seconds in UTC: the fallback when the platform gives no local date. */
    fun utcDate(epochSeconds: Long): String {
        val (y, m, d) = fromDays(epochSeconds.floorDiv(86_400L))
        return iso(y, m, d)
    }

    fun parts(iso: String): DateParts? = TodayRules.dateParts(iso)

    /** `10:30` from an ISO date-time, null for a date alone or an unparsable string. */
    fun time(isoDateTime: String): String? {
        val t = isoDateTime.trim()
        if (t.length < 16 || (t[10] != 'T' && t[10] != ' ') || t[13] != ':') return null
        val h = t.substring(11, 13).toIntOrNull() ?: return null
        val m = t.substring(14, 16).toIntOrNull() ?: return null
        return if (h in 0..23 && m in 0..59) t.substring(11, 16) else null
    }
}
