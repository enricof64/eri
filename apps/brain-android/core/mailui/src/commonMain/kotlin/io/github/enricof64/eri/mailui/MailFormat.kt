// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.mail.MailDates

/** How a message time is shown, before it becomes text: the time today, a day this year, or a day of another year. */
sealed interface WhenLabel {
    data class Time(val hhmm: String) : WhenLabel
    data class Day(val day: Int, val month: Int) : WhenLabel
    data class DayYear(val day: Int, val month: Int, val year: Int) : WhenLabel
    data object None : WhenLabel
}

object MailFormat {
    /** [iso] as a label at [nowMs], in the zone [offsetMin] minutes east of UTC. */
    fun whenLabel(iso: String, nowMs: Long, offsetMin: Int): WhenLabel {
        val ms = MailDates.epochMs(iso) ?: return WhenLabel.None
        val local = MailDates.iso(ms + offsetMin * 60_000L)           // the digits are the local ones, the "+00:00" is a lie we ignore
        val today = MailDates.iso(nowMs + offsetMin * 60_000L)
        if (local.substring(0, 10) == today.substring(0, 10)) return WhenLabel.Time(local.substring(11, 16))
        val y = local.substring(0, 4).toInt(); val m = local.substring(5, 7).toInt(); val d = local.substring(8, 10).toInt()
        return if (y == today.substring(0, 4).toInt()) WhenLabel.Day(d, m) else WhenLabel.DayYear(d, m, y)
    }

    /** The letter in the avatar circle: the first letter or digit of the name, upper case; `?` when there is none. */
    fun initial(name: String): String = name.firstOrNull { it.isLetterOrDigit() }?.uppercaseChar()?.toString() ?: "?"

    /** «Bob, Carla +1» for a conversation: the participants, at most two names. */
    fun senders(participants: List<String>, fallback: String): String = when {
        participants.isEmpty() -> fallback
        participants.size <= 2 -> participants.joinToString(", ")
        else -> participants.take(2).joinToString(", ") + " +" + (participants.size - 2)
    }
}
