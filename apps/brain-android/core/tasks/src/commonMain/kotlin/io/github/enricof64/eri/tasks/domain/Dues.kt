// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.UtcOffset
import kotlinx.datetime.daysUntil
import kotlinx.datetime.offsetIn
import kotlinx.datetime.minus
import kotlinx.datetime.number
import kotlinx.datetime.plus
import kotlinx.datetime.toInstant
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

/**
 * A due value in the phone's zone: a whole day ([time] null) or a moment. The wire form (SPEC §36.2) is `YYYY-MM-DD`
 * or ISO with offset. On kotlinx-datetime, so that Android and iOS use the one type (Android's `java.time` `Due` is gone, SPEC 526).
 */
data class DueValue(val date: LocalDate, val time: LocalTime? = null, val zone: TimeZone = TimeZone.UTC) {
    val isDay: Boolean get() = time == null

    /** The moment of a timed due; null for a day. */
    val instant: Instant? get() = time?.let { LocalDateTime(date, it).toInstant(zone) }

    /** When it counts as passed: a day at its end (23:59), a time at that moment. */
    fun deadline(): Instant = instant ?: LocalDateTime(date, LocalTime(23, 59)).toInstant(zone)

    /** Start of the due day, for ordering days and moments on one line. */
    fun orderKey(): Long = (instant ?: LocalDateTime(date, LocalTime(0, 0)).toInstant(zone)).epochSeconds

    fun wire(): String = if (time == null) date.toString() else Dues.atWire(date, time, zone)

    /** The same due, [days] days later, keeping the wall clock time (a daylight-saving shift does not move it). */
    fun plusDays(days: Int): DueValue = copy(date = date.plus(days, DateTimeUnit.DAY))

    fun onDay(day: LocalDate): DueValue = copy(date = day)
}

object Dues {
    /** `2026-10-16` or `2026-10-16T09:30:00+02:00` (also `Z`, or without offset = already in [zone]); null if it is neither. */
    fun parse(s: String?, zone: TimeZone): DueValue? {
        if (s.isNullOrBlank()) return null
        return runCatching {
            if (s.length == 10) DueValue(LocalDate.parse(s), null, zone)
            else {
                val local = runCatching { Instant.parse(s).toLocalDateTime(zone) }.getOrElse { LocalDateTime.parse(s) }
                DueValue(local.date, LocalTime(local.hour, local.minute, local.second), zone)
            }
        }.getOrNull()
    }

    /** `yyyy-MM-dd'T'HH:mm:ssXXX` of [date] at [time] in [zone]. */
    fun atWire(date: LocalDate, time: LocalTime, zone: TimeZone): String {
        val at = LocalDateTime(date, LocalTime(time.hour, time.minute, time.second))
        val offset: UtcOffset = at.toInstant(zone).offsetIn(zone)
        return "${date}T${two(at.hour)}:${two(at.minute)}:${two(at.second)}${offsetWire(offset)}"
    }

    private fun two(n: Int) = if (n < 10) "0$n" else n.toString()

    /** `Z` for UTC, else `+HH:MM`. */
    private fun offsetWire(o: UtcOffset): String {
        val s = o.totalSeconds
        if (s == 0) return "Z"
        val a = if (s < 0) -s else s
        return (if (s < 0) "-" else "+") + two(a / 3600) + ":" + two(a % 3600 / 60)
    }

    /** Whole days from [from] to [to] (negative if [to] is earlier). */
    fun daysBetween(from: LocalDate, to: LocalDate): Int = from.daysUntil(to)

    fun daysIn(month: LocalDate): Int =
        LocalDate(month.year, month.month.number, 1).plus(1, DateTimeUnit.MONTH).minus(1, DateTimeUnit.DAY).day
}
