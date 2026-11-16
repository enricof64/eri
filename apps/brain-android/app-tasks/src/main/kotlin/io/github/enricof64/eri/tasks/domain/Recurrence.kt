package io.github.enricof64.eri.tasks.domain

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import kotlinx.datetime.toJavaLocalDate
import kotlinx.datetime.toKotlinLocalDate

/**
 * A due value: a day, or a moment in the phone's zone. The wire form is
 * `YYYY-MM-DD` or ISO with offset (SPEC §36.2).
 */
sealed interface Due {
    val date: LocalDate

    data class Day(override val date: LocalDate) : Due
    data class At(val at: ZonedDateTime) : Due {
        override val date: LocalDate get() = at.toLocalDate()
    }

    fun wire(): String = when (this) {
        is Day -> date.toString()
        is At -> at.toOffsetDateTime().format(WIRE)
    }

    /** When it counts as passed: a day at its end, a time at that moment. */
    fun deadline(zone: ZoneId): ZonedDateTime = when (this) {
        is Day -> date.atTime(23, 59).atZone(zone)
        is At -> at
    }

    companion object {
        val WIRE: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ssXXX")

        fun parse(s: String?, zone: ZoneId): Due? {
            if (s.isNullOrBlank()) return null
            return runCatching {
                if (s.length == 10) Day(LocalDate.parse(s))
                else At(runCatching { OffsetDateTime.parse(s).atZoneSameInstant(zone) }
                    .getOrElse { LocalDateTime.parse(s).atZone(zone) })
            }.getOrNull()
        }
    }
}

/**
 * Next occurrence of a recurring task — twin of the server's `recur.py`
 * (same subset of RRULE, same cases in RecurrenceTest / test_tasks_ical.py).
 * Completing a recurring task moves its due date here instead of closing it.
 */
object Recurrence {
    // The date arithmetic is shared with iOS (RecurrenceRules in :core:tasks); here only the zoned `Due` wrapping.
    fun parse(rule: String?): Map<String, String> = RecurrenceRules.parse(rule)

    /** The occurrence after [due] and after [after]; null = the series is over. */
    fun nextDue(due: Due, rule: String, after: LocalDate? = null): Due? {
        val next = RecurrenceRules.nextDate(due.date.toKotlinLocalDate(), rule, after?.toKotlinLocalDate())?.toJavaLocalDate()
            ?: return null
        return when (due) {
            is Due.Day -> Due.Day(next)
            is Due.At -> Due.At(due.at.plusDays(ChronoUnit.DAYS.between(due.date, next)))
        }
    }

    /** The rule of the remaining series (COUNT minus one). */
    fun advance(rule: String): String = RecurrenceRules.advance(rule)

    /** A short human description, «ogni mese» / «every 2 weeks». */
    fun describe(rule: String?, italian: Boolean): String? = RecurrenceRules.describe(rule, italian)
}
