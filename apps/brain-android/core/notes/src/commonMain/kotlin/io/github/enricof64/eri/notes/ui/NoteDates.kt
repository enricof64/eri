// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.notes.data.LocalNote

/**
 * What the list needs from the platform's calendar and locale (Android uses `java.time` and `DateUtils`, iOS
 * `NSCalendar`/`NSDateFormatter`): the screens stay platform-free. All times are seconds since the epoch.
 */
interface NoteDates {
    /** The start of the current week (first day per the locale), local time. */
    fun weekStart(now: Long): Long
    fun year(epoch: Long): Int
    /** 1..12, local time. */
    fun month(epoch: Long): Int
    /** Whole calendar days between [modified] and [now] (local time); 0 = today. */
    fun daysAgo(modified: Long, now: Long): Long
    /** «October» (standalone, localized). */
    fun monthName(month: Int): String
    /** «6 Oct» / «6 Oct 2025», localized. */
    fun shortDate(epoch: Long, withYear: Boolean): String
    /** «2 hours ago» for the last days, localized. */
    fun relative(modified: Long, now: Long): String
    /** [s] in capitals as the language wants them (Turkish dotted İ): the month headings of the list. */
    fun upper(s: String): String = s.uppercase()
}

/** UTC and English: tests and the case where the platform gives nothing. */
object UtcNoteDates : NoteDates {
    private val months = listOf("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
    private fun floorDiv(a: Long, b: Long) = Math2.floorDiv(a, b)

    /** Civil date of an epoch day (Howard Hinnant's algorithm): year, month, day. */
    private fun civil(epochDay: Long): Triple<Int, Int, Int> {
        val z = epochDay + 719468
        val era = floorDiv(z, 146097)
        val doe = z - era * 146097
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = (doy - (153 * mp + 2) / 5 + 1).toInt()
        val m = (if (mp < 10) mp + 3 else mp - 9).toInt()
        val y = (yoe + era * 400 + if (m <= 2) 1 else 0).toInt()
        return Triple(y, m, d)
    }

    override fun weekStart(now: Long): Long {
        val day = floorDiv(now, 86_400)
        val sinceMonday = Math2.floorMod(day + 3, 7) // 1970-01-01 was a Thursday
        return (day - sinceMonday) * 86_400
    }

    override fun year(epoch: Long) = civil(floorDiv(epoch, 86_400)).first
    override fun month(epoch: Long) = civil(floorDiv(epoch, 86_400)).second
    override fun daysAgo(modified: Long, now: Long) = floorDiv(now, 86_400) - floorDiv(modified, 86_400)
    override fun monthName(month: Int) = months[(month - 1).coerceIn(0, 11)]
    override fun shortDate(epoch: Long, withYear: Boolean): String {
        val (y, m, d) = civil(floorDiv(epoch, 86_400))
        return "$d ${months[m - 1].take(3)}" + if (withYear) " $y" else ""
    }
    override fun relative(modified: Long, now: Long): String {
        val s = (now - modified).coerceAtLeast(0)
        return when {
            s < 3_600 -> "${s / 60} min ago"
            s < 86_400 -> "${s / 3_600} h ago"
            else -> "${s / 86_400} d ago"
        }
    }
}

internal object Math2 {
    fun floorDiv(a: Long, b: Long): Long { val q = a / b; return if (a % b != 0L && (a < 0) != (b < 0)) q - 1 else q }
    fun floorMod(a: Long, b: Long): Long = a - floorDiv(a, b) * b
}

/** The list grouped by period (as on Android): «THIS WEEK», then one group per month (+ year when not this year). */
object NotePeriods {
    sealed interface Period {
        data object ThisWeek : Period
        data class Month(val year: Int, val month: Int) : Period
    }

    data class Group(val period: Period, val notes: List<LocalNote>)

    /** [notes] keep their order; a period seen again joins its group. */
    fun group(notes: List<LocalNote>, now: Long, dates: NoteDates): List<Group> {
        val weekStart = dates.weekStart(now)
        val groups = LinkedHashMap<Period, MutableList<LocalNote>>()
        for (n in notes) {
            val p = if (n.modified >= weekStart) Period.ThisWeek else Period.Month(dates.year(n.modified), dates.month(n.modified))
            groups.getOrPut(p) { ArrayList() } += n
        }
        return groups.map { (p, ns) -> Group(p, ns) }
    }

    /** «OCTOBER», or «DECEMBER 2025» when not this year. */
    fun monthLabel(p: Period.Month, currentYear: Int, dates: NoteDates): String {
        val name = dates.monthName(p.month)
        return dates.upper(if (p.year == currentYear) name else "$name ${p.year}")
    }

    /**
     * The card's date: [justNow] («now») for the first minute (also a modified time slightly in the future: clocks differ,
     * and the platform formatter would say «in 0 seconds»), relative for the last week, else «6 Oct» (+ year when not this year).
     */
    fun cardDate(modified: Long, now: Long, dates: NoteDates, justNow: String, justNowSeconds: Long = 60): String {
        if (now - modified < justNowSeconds) return justNow
        val days = dates.daysAgo(modified, now)
        if (days in 0..6) return dates.relative(modified, now)
        return dates.shortDate(modified, withYear = dates.year(modified) != dates.year(now))
    }
}
