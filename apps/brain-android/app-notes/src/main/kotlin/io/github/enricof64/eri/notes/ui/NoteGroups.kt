package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.notes.data.LocalNote
import java.time.DayOfWeek
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.TextStyle
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters
import java.util.Locale

/**
 * The list grouped by period (redesign v1): «QUESTA SETTIMANA», then one group
 * per month («OTTOBRE», «SETTEMBRE», «DICEMBRE 2025» for another year). Pure:
 * the clock, the zone and the first day of the week come from the caller.
 */
object NoteGroups {
    sealed interface Period {
        /** Since the first day of the current week (also a note «from the future»: a wrong clock elsewhere). */
        data object ThisWeek : Period
        data class Month(val year: Int, val month: Int) : Period
    }

    data class Group(val period: Period, val notes: List<LocalNote>)

    fun periodOf(modifiedSeconds: Long, today: LocalDate, zone: ZoneId, firstDay: DayOfWeek): Period {
        val weekStart = today.with(TemporalAdjusters.previousOrSame(firstDay))
        val d = Instant.ofEpochSecond(modifiedSeconds).atZone(zone).toLocalDate()
        return if (!d.isBefore(weekStart)) Period.ThisWeek else Period.Month(d.year, d.monthValue)
    }

    /** [notes] in their order (most recent first), cut where the period changes. */
    fun group(notes: List<LocalNote>, nowSeconds: Long, zone: ZoneId, firstDay: DayOfWeek): List<Group> {
        val today = Instant.ofEpochSecond(nowSeconds).atZone(zone).toLocalDate()
        // first-appearance order; a period seen again (unsorted input) joins its group
        val groups = LinkedHashMap<Period, MutableList<LocalNote>>()
        for (n in notes) groups.getOrPut(periodOf(n.modified, today, zone, firstDay)) { ArrayList() } += n
        return groups.map { (p, ns) -> Group(p, ns) }
    }

    /** «OTTOBRE», or «DICEMBRE 2025» when not this year (overline: upper case). */
    fun monthLabel(p: Period.Month, currentYear: Int, locale: Locale): String {
        val name = java.time.Month.of(p.month).getDisplayName(TextStyle.FULL_STANDALONE, locale)
        val label = if (p.year == currentYear) name else "$name ${p.year}"
        return label.uppercase(locale)
    }

    /**
     * The date on a card: «adesso» style relative text is the caller's job for
     * the last days ([daysAgo] < 7); otherwise «6 ott» (this year) or «6 ott 2025».
     */
    fun daysAgo(modifiedSeconds: Long, nowSeconds: Long, zone: ZoneId): Long {
        val d = Instant.ofEpochSecond(modifiedSeconds).atZone(zone).toLocalDate()
        val today = Instant.ofEpochSecond(nowSeconds).atZone(zone).toLocalDate()
        return ChronoUnit.DAYS.between(d, today)
    }
}
