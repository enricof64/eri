// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import android.text.format.DateUtils
import java.time.DayOfWeek
import java.time.Instant
import java.time.ZoneId
import java.time.temporal.ChronoUnit
import java.time.temporal.TemporalAdjusters
import java.time.temporal.WeekFields
import java.util.Locale

/** The shared screens' [NoteDates] from Android's calendar and language (`java.time`, `DateUtils`): what the list and the settings used to compute inline. */
class AndroidNoteDates(
    private val zone: ZoneId = ZoneId.systemDefault(),
    private val locale: Locale = Locale.getDefault(),
    /** The list's cards: today in minutes, older days in whole days («yesterday»). The settings line keeps minutes at any age. */
    private val relativeByCalendarDay: Boolean = false,
) : NoteDates {
    private val firstDay: DayOfWeek get() = WeekFields.of(locale).firstDayOfWeek
    private fun date(epoch: Long) = Instant.ofEpochSecond(epoch).atZone(zone)

    override fun weekStart(now: Long): Long =
        date(now).toLocalDate().with(TemporalAdjusters.previousOrSame(firstDay)).atStartOfDay(zone).toEpochSecond()

    override fun year(epoch: Long): Int = date(epoch).year
    override fun month(epoch: Long): Int = date(epoch).monthValue
    override fun daysAgo(modified: Long, now: Long): Long = ChronoUnit.DAYS.between(date(modified).toLocalDate(), date(now).toLocalDate())

    override fun monthName(month: Int): String =
        java.time.Month.of(month.coerceIn(1, 12)).getDisplayName(java.time.format.TextStyle.FULL_STANDALONE, locale)

    override fun shortDate(epoch: Long, withYear: Boolean): String {
        val pattern = android.text.format.DateFormat.getBestDateTimePattern(locale, if (withYear) "dMMMy" else "dMMM")
        return java.time.format.DateTimeFormatter.ofPattern(pattern, locale).format(date(epoch)).replace(".", "")
    }

    /** «2 minutes ago», «yesterday»…: the system's wording. */
    override fun relative(modified: Long, now: Long): String {
        val unit = if (relativeByCalendarDay && daysAgo(modified, now) != 0L) DateUtils.DAY_IN_MILLIS else DateUtils.MINUTE_IN_MILLIS
        return DateUtils.getRelativeTimeSpanString(modified * 1000, now * 1000, unit).toString()
    }

    override fun upper(s: String): String = s.uppercase(locale)
}
