// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent

/** A calendar date read from the server's `YYYY-MM-DD` ([weekday]: 0 = Monday … 6 = Sunday, [month]: 1..12). */
data class DateParts(val year: Int, val month: Int, val day: Int, val weekday: Int)

/** Where an event stands against the clock. */
enum class EventState { ALL_DAY, UPCOMING, NOW, ENDED }

/** What the header chips count. [events] is every event of the day, as Android's «N events today» chip does (not only what is still to come). */
data class DayCounts(val events: Int, val tasks: Int, val overdue: Int, val birthdays: Int)

/** The morning brief's first line and the conversation it opens. */
data class BriefLine(val text: String, val conversationId: String?)

/**
 * The pure rules of «Oggi»: no clock of its own (the caller passes epoch seconds), no platform, no time zone.
 * The server already formats the times («HH:mm» local) and gives `start_ts`/`end_ts` in epoch seconds
 * (SPEC §177.2), so everything here is integer arithmetic.
 */
object TodayRules {

    /** `2026-11-16` (or an ISO date-time starting with it) → its parts, null when it is not a real date. */
    fun dateParts(iso: String?): DateParts? {
        val s = iso?.trim()?.take(10) ?: return null
        if (s.length != 10 || s[4] != '-' || s[7] != '-') return null
        val y = s.substring(0, 4).toIntOrNull() ?: return null
        val m = s.substring(5, 7).toIntOrNull() ?: return null
        val d = s.substring(8, 10).toIntOrNull() ?: return null
        if (m !in 1..12 || d !in 1..daysInMonth(y, m)) return null
        return DateParts(y, m, d, weekday(y, m, d))
    }

    private fun isLeap(y: Int) = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0

    private fun daysInMonth(y: Int, m: Int): Int = when (m) {
        2 -> if (isLeap(y)) 29 else 28
        4, 6, 9, 11 -> 30
        else -> 31
    }

    /** Sakamoto's method, shifted so that 0 = Monday. */
    internal fun weekday(y: Int, m: Int, d: Int): Int {
        val t = intArrayOf(0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4)
        val yy = if (m < 3) y - 1 else y
        val sundayFirst = (yy + yy / 4 - yy / 100 + yy / 400 + t[m - 1] + d) % 7   // 0 = Sunday
        return (sundayFirst + 6) % 7
    }

    fun state(e: AgendaWidgetEvent, nowSec: Long): EventState = when {
        e.allDay -> EventState.ALL_DAY
        e.endTs > 0 && e.endTs <= nowSec -> EventState.ENDED
        e.startTs <= nowSec -> EventState.NOW
        else -> EventState.UPCOMING
    }

    /** Today's events in the server's order (all-day first, then by start). Android lists the whole day; what has ended is shown dimmed (see [state]), not hidden. */
    fun visibleEvents(day: AgendaWidgetDay, @Suppress("UNUSED_PARAMETER") nowSec: Long): List<AgendaWidgetEvent> = day.events

    /** An event started before today has «00:00» as its time: show it as running, not as a midnight appointment. */
    fun startedBeforeToday(e: AgendaWidgetEvent): Boolean = !e.allDay && e.time == "00:00" && e.startTs > 0 && e.endTs > e.startTs

    fun counts(day: AgendaWidgetDay, nowSec: Long): DayCounts = DayCounts(
        events = day.events.size,
        tasks = day.tasks.size + day.tasksMore,
        overdue = day.tasks.count { it.overdue },
        birthdays = day.birthdays.size,
    )

    fun brief(day: AgendaWidgetDay): BriefLine? =
        day.summary?.trim()?.takeIf { it.isNotEmpty() }?.let { BriefLine(it, day.conversationId?.takeIf(String::isNotBlank)) }

    /** Whether there is anything at all to show (the empty state of the whole screen). */
    fun isEmptyDay(day: AgendaWidgetDay, nowSec: Long): Boolean =
        visibleEvents(day, nowSec).isEmpty() && day.tasks.isEmpty() && day.birthdays.isEmpty() &&
            day.reminders.isEmpty() && brief(day) == null

    /** Sections the server could not read, as the server names them (`events`, `tasks`, …), unknown names dropped. */
    fun failedSections(day: AgendaWidgetDay): List<String> =
        day.errors.filter { it in KNOWN_SECTIONS }.distinct()

    val KNOWN_SECTIONS = setOf("events", "tasks", "birthdays", "reminders")
}
