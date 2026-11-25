package io.github.enricof64.eri.tasks.domain

import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import kotlinx.datetime.toJavaLocalDate
import kotlinx.datetime.toKotlinLocalDate
import kotlinx.datetime.toKotlinTimeZone

/**
 * The Android screens' `java.time` view of a due value (day or moment in the phone's zone) for formatting and
 * pickers. Parsing and the wire form are the shared [Dues] / [DueValue] (`:core:tasks`), so Android and iOS read and
 * write exactly the same strings (SPEC §36.2).
 */
sealed interface Due {
    val date: LocalDate

    data class Day(override val date: LocalDate) : Due
    data class At(val at: ZonedDateTime) : Due {
        override val date: LocalDate get() = at.toLocalDate()
    }

    /** When it counts as passed: a day at its end, a time at that moment. */
    fun deadline(zone: ZoneId): ZonedDateTime = when (this) {
        is Day -> date.atTime(23, 59).atZone(zone)
        is At -> at
    }

    fun wire(): String = when (this) {
        is Day -> DueValue(date.toKotlinLocalDate()).wire()
        is At -> DueValue(at.toLocalDate().toKotlinLocalDate(), kotlinx.datetime.LocalTime(at.hour, at.minute, at.second), at.zone.toKotlinTimeZone()).wire()
    }

    companion object {
        fun parse(s: String?, zone: ZoneId): Due? {
            val v = Dues.parse(s, zone.toKotlinTimeZone()) ?: return null
            val day = v.date.toJavaLocalDate()
            val t = v.time ?: return Day(day)
            return At(day.atTime(LocalTime.of(t.hour, t.minute, t.second)).atZone(zone))
        }
    }
}
