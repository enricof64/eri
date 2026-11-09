package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.calls.PhoneNumbers
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId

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
)

/** Consecutive calls with the same number and kind collapse into one row with a count, as every dialer does. */
data class RecentGroup(val first: RecentCall, val count: Int, val ids: List<Long> = listOf(first.id)) {
    val title: String get() = first.name?.takeIf { it.isNotBlank() } ?: first.number
}

object Recents {
    fun group(calls: List<RecentCall>): List<RecentGroup> {
        val out = ArrayList<RecentGroup>()
        for (c in calls.sortedByDescending { it.atMillis }) {
            val last = out.lastOrNull()
            if (last != null && last.first.kind == c.kind &&
                (last.first.number == c.number || PhoneNumbers.same(last.first.number, c.number))
            ) {
                out[out.lastIndex] = last.copy(count = last.count + 1, ids = last.ids + c.id)
            } else out += RecentGroup(c, 1)
        }
        return out
    }

    /** Section headers: «Oggi», «Ieri», then the date. */
    enum class Day { TODAY, YESTERDAY, OLDER }

    fun day(atMillis: Long, now: Long, zone: ZoneId = ZoneId.systemDefault()): Day {
        val d = Instant.ofEpochMilli(atMillis).atZone(zone).toLocalDate()
        val today = Instant.ofEpochMilli(now).atZone(zone).toLocalDate()
        return when (d) {
            today -> Day.TODAY
            today.minusDays(1) -> Day.YESTERDAY
            else -> Day.OLDER
        }
    }

    fun missedCount(calls: List<RecentCall>, sinceMillis: Long): Int =
        calls.count { it.kind == RecentKind.MISSED && it.atMillis > sinceMillis }

    /** «1:05», «12:30», «1:02:03». */
    fun duration(seconds: Long): String {
        val h = seconds / 3600
        val m = (seconds % 3600) / 60
        val s = seconds % 60
        return if (h > 0) "%d:%02d:%02d".format(h, m, s) else "%d:%02d".format(m, s)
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
