// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.shared.model.ScheduleFilter
import io.github.enricof64.eri.shared.model.ScheduleMessage
import java.time.Duration
import java.time.LocalDate
import java.time.OffsetDateTime

// SPEC brain-assist §362: the pure half of the calendar card in ERI Messaggi.

/** Newest message must be this recent for the check to run (an old «domani alle 10» is not worth a call). */
internal const val SCHEDULE_MAX_AGE_MILLIS = 3L * 24 * 3600 * 1000

/**
 * The messages the server may see for a card check: plain text only, never an SMS read from this phone
 * (SPEC §360 still tells the person those never leave it; the owner's decision to sync them is separate work),
 * at most the last [ScheduleFilter.MAX_MESSAGES], each clipped. Empty when the newest one is too old.
 */
internal fun buildScheduleMessages(messages: List<ChatMessage>, nowMillis: Long): List<ScheduleMessage> {
    val usable = messages.filter { !it.fromPhone && it.msgtype == "m.text" && it.body.isNotBlank() }
    val last = usable.lastOrNull() ?: return emptyList()
    if (nowMillis - last.timestampMillis > SCHEDULE_MAX_AGE_MILLIS) return emptyList()
    return usable.takeLast(ScheduleFilter.MAX_MESSAGES).map {
        ScheduleMessage(if (it.mine) "me" else "them", it.body.take(ScheduleFilter.MAX_CHARS))
    }
}

/** The check is worth a call only when the last three messages pass the on-device filter. */
internal fun scheduleTrigger(messages: List<ScheduleMessage>): String? {
    val t = messages.takeLast(3).joinToString("\n") { it.text }
    return t.takeIf { ScheduleFilter.matches(it) }
}

/** `today` / `tomorrow` / `after` / null (a date to print) for [start] seen from [today]. */
internal fun relativeDay(start: OffsetDateTime, today: LocalDate): Int? {
    val d = Duration.between(today.atStartOfDay(), start.toLocalDate().atStartOfDay()).toDays().toInt()
    return d.takeIf { it in 0..2 }
}

/** A new start with the day and time the person picked, keeping the zone offset and the duration of the old slot. */
internal fun shiftSlot(start: OffsetDateTime, end: OffsetDateTime?, date: LocalDate, hour: Int, minute: Int): Pair<OffsetDateTime, OffsetDateTime> {
    val newStart = start.withYear(date.year).withMonth(date.monthValue).withDayOfMonth(date.dayOfMonth).withHour(hour).withMinute(minute)
    val len = if (end != null && end.isAfter(start)) Duration.between(start, end) else Duration.ofHours(1)
    return newStart to newStart.plus(len)
}
