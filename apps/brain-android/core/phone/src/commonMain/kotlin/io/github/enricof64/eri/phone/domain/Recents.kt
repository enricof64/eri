// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.daysUntil
import kotlinx.datetime.minus
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

enum class RecentKind { INCOMING, OUTGOING, MISSED, REJECTED, BLOCKED }

/** A row of the system call log (CallLog.Calls). */
data class RecentCall(
    val id: Long,
    val number: String,
    val name: String?,
    val kind: RecentKind,
    val atMillis: Long,
    val durationSeconds: Long,
    /** The SIM / account label when the phone has more than one. */
    val account: String? = null,
    /** Where the row comes from when it is not the system call log: `whatsapp` (SPEC §895, notification-derived). */
    val source: String? = null,
    /** A WhatsApp video call (only set on rows with a [source]). */
    val video: Boolean = false,
    /** The address-book contact a WhatsApp row was matched to by name (only when exactly one fits); null = name only. */
    val contactId: Long? = null,
)

/** Consecutive calls with the same number and kind collapse into one row with a count, as every dialer does. */
data class RecentGroup(val first: RecentCall, val count: Int, val ids: List<Long> = listOf(first.id)) {
    val title: String get() = first.name?.takeIf { it.isNotBlank() } ?: first.number
}

object Recents {
    /**
     * Consecutive same-number/same-kind calls collapse into one row (DESIGN.md §3: a mono
     * "×N"), but never across a calendar-day boundary — a 23:59 call and a 00:01 call to the
     * same number must not merge into one row sitting under the wrong day's card.
     */
    fun group(calls: List<RecentCall>, zone: TimeZone = TimeZone.currentSystemDefault()): List<RecentGroup> {
        val out = ArrayList<RecentGroup>()
        for (c in calls.sortedByDescending { it.atMillis }) {
            val last = out.lastOrNull()
            val sameDay = last != null && localDate(last.first.atMillis, zone) == localDate(c.atMillis, zone)
            if (last != null && sameDay && last.first.kind == c.kind && last.first.source == c.source &&
                sameCaller(last.first, c)
            ) {
                out[out.lastIndex] = last.copy(count = last.count + 1, ids = last.ids + c.id)
            } else out += RecentGroup(c, 1)
        }
        return out
    }

    /** A row with no number (a WhatsApp notification only knows the name) is the same caller only by name. */
    private fun sameCaller(a: RecentCall, b: RecentCall): Boolean =
        if (a.number.isBlank() || b.number.isBlank()) a.number.isBlank() && b.number.isBlank() && a.name == b.name
        else a.number == b.number || PhoneNumbers.same(a.number, b.number)

    private fun localDate(atMillis: Long, zone: TimeZone): LocalDate = Instant.fromEpochMilliseconds(atMillis).toLocalDateTime(zone).date

    /** p2.10 (DESIGN.md §3 «Ultime chiamate»): this contact's own calls, by match key (prefix/spacing-proof). */
    fun forNumbers(calls: List<RecentCall>, numbers: List<String>): List<RecentCall> =
        calls.filter { c -> numbers.any { n -> PhoneNumbers.same(n, c.number) } }

    /** Section headers (DESIGN.md §3): «Oggi», «Ieri», the weekday name for the rest of the past week, then the date. */
    enum class Day { TODAY, YESTERDAY, THIS_WEEK, OLDER }

    fun day(atMillis: Long, now: Long, zone: TimeZone = TimeZone.currentSystemDefault()): Day {
        val d = localDate(atMillis, zone)
        val today = localDate(now, zone)
        val daysAgo = d.daysUntil(today)
        return when {
            d == today -> Day.TODAY
            d == today.minus(1, DateTimeUnit.DAY) -> Day.YESTERDAY
            daysAgo in 2..6 -> Day.THIS_WEEK
            else -> Day.OLDER
        }
    }

    /** The full weekday name («lunedì»…) for [Day.THIS_WEEK]'s header; [Overline] uppercases it. */
    fun weekdayName(atMillis: Long, zone: TimeZone = TimeZone.currentSystemDefault(), languageTag: String? = null): String =
        weekdayDisplayName(Instant.fromEpochMilliseconds(atMillis).toLocalDateTime(zone).dayOfWeek, languageTag)

    fun missedCount(calls: List<RecentCall>, sinceMillis: Long): Int =
        calls.count { it.kind == RecentKind.MISSED && it.atMillis > sinceMillis }

    /**
     * The tab badge: missed calls of the last [windowMillis] that the person has not dealt
     * with. A missed call is dealt with when it is older than [seenAtMillis] (Recenti was
     * opened after it) or when a later call to or from the same number went through
     * (called back, or the person rang again). Time alone never clears it before the window ends.
     */
    fun unseenMissed(calls: List<RecentCall>, seenAtMillis: Long, nowMillis: Long, windowMillis: Long = 86_400_000L): Int {
        val since = maxOf(seenAtMillis, nowMillis - windowMillis)
        return calls.count { m ->
            m.kind == RecentKind.MISSED && m.atMillis > since &&
                calls.none { o ->
                    o.atMillis > m.atMillis && o.durationSeconds > 0 &&
                        (o.kind == RecentKind.OUTGOING || o.kind == RecentKind.INCOMING) && PhoneNumbers.same(o.number, m.number)
                }
        }
    }

    /** «1:05», «12:30», «1:02:03». */
    fun duration(seconds: Long): String {
        val h = seconds / 3600
        val m = (seconds % 3600) / 60
        val s = seconds % 60
        fun two(n: Long) = n.toString().padStart(2, '0')
        return if (h > 0) "$h:${two(m)}:${two(s)}" else "$m:${two(s)}"
    }
}

/** What «dopo la chiamata» sends to the Brain: the text is built here so it is tested. */
object AfterCall {
    fun memoryText(who: String, note: String, date: LocalDate): String =
        "Telefonata con $who del $date: ${note.trim()}"

    fun taskTitle(who: String, note: String): String =
        note.trim().lineSequence().firstOrNull { it.isNotBlank() }?.take(120) ?: "Richiamare $who"

    /** Tags of a memory written from the dialer (lowercase, as the Brain wants). */
    val TAGS = listOf("telefonata", "eri-telefono")
}
