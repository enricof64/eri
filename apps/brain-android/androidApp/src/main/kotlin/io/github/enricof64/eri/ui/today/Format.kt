// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.today

import io.github.enricof64.eri.R
import io.github.enricof64.eri.ui.AppText
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * Date and time formatting in the device locale (the name is historical), tolerant of the backend's ISO strings.
 * The formatters are built per call: the locale can change while the app runs.
 */
object ItFormat {
    private val loc: Locale get() = Locale.getDefault()
    private val longDate: DateTimeFormatter get() = DateTimeFormatter.ofPattern("EEEE d MMMM", loc)
    private val shortDate: DateTimeFormatter get() = DateTimeFormatter.ofPattern("d MMM", loc)
    private val hm: DateTimeFormatter get() = DateTimeFormatter.ofPattern("HH:mm", loc)

    fun greeting(now: LocalTime = LocalTime.now()): String = when (now.hour) {
        in 5..11 -> AppText.s(R.string.greeting_morning)
        in 12..17 -> AppText.s(R.string.greeting_afternoon)
        in 18..22 -> AppText.s(R.string.greeting_evening)
        else -> AppText.s(R.string.greeting_night)
    }

    fun longDate(iso: String?): String {
        val d = iso?.let { runCatching { LocalDate.parse(it.take(10)) }.getOrNull() } ?: LocalDate.now()
        return d.format(longDate).replaceFirstChar { c -> c.titlecase(loc) }
    }

    fun parseDateTime(iso: String): LocalDateTime? {
        if (iso.isBlank()) return null
        return runCatching { OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault()).toLocalDateTime() }.getOrNull()
            ?: runCatching { LocalDateTime.parse(iso) }.getOrNull()
            ?: runCatching { LocalDate.parse(iso.take(10)).atStartOfDay() }.getOrNull()
    }

    fun time(iso: String): String = parseDateTime(iso)?.format(hm) ?: ""

    /** "today", "tomorrow", "in 3 days", "yesterday", "2 days ago", otherwise the date. */
    fun relativeDay(iso: String?, today: LocalDate = LocalDate.now()): String {
        val d = iso?.let { runCatching { LocalDate.parse(it.take(10)) }.getOrNull() } ?: return ""
        val diff = ChronoUnit.DAYS.between(today, d)
        return when {
            diff == 0L -> AppText.s(R.string.relday_today)
            diff == 1L -> AppText.s(R.string.relday_tomorrow)
            diff == -1L -> AppText.s(R.string.relday_yesterday)
            diff in 2..6 -> AppText.s(R.string.relday_in_days, diff.toInt())
            diff in -6..-2 -> AppText.s(R.string.relday_days_ago, (-diff).toInt())
            else -> d.format(shortDate)
        }
    }

    private val dmy: DateTimeFormatter get() = DateTimeFormatter.ofPattern("d MMM yyyy", loc) // i18n-ok: date pattern

    /** «19 lug 2026»: per assi dei grafici e date lontane. */
    fun dateShort(iso: String?): String =
        iso?.let { runCatching { LocalDate.parse(it.take(10)).format(dmy) }.getOrNull() } ?: ""

    fun isToday(iso: String): Boolean = parseDateTime(iso)?.toLocalDate() == LocalDate.now()
}
