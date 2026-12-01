// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.reminders

import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.domain.Dues
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.minus
import kotlinx.datetime.toInstant
import kotlin.time.Duration.Companion.minutes

/** One notification to schedule: when ([atMillis]), for which task ([localId]) and which of its reminders ([index]). */
data class ReminderAlarm(val localId: String, val index: Int, val atMillis: Long, val title: String, val body: String) {
    /** Stable request id of this reminder; the platform replaces every `rem:` request on each plan. */
    val id: String get() = ID_PREFIX + localId + ":" + index

    companion object {
        const val ID_PREFIX = "rem:"
        /** The one-shot «snooze 1 h» of a task: kept out of the replace, or the next sync would wipe it. */
        fun snoozeId(localId: String) = "snz:$localId"
    }
}

/**
 * When the reminders of the open tasks ring (pure; Android asks for it with `limit = Int.MAX_VALUE`, SPEC 526): `at` as given; `before_min` relative to
 * the due time (a due day without a time counts from [dayHour], 9:00); only the future, within [horizonDays], the earliest
 * [limit] (iOS keeps at most 64 pending local notifications).
 */
object ReminderSchedule {
    fun alarms(tasks: List<LocalTask>, nowMillis: Long, zone: TimeZone, dayHour: Int = 9, horizonDays: Int = 60, limit: Int = 60): List<ReminderAlarm> {
        val end = nowMillis + horizonDays * 86_400_000L
        val out = ArrayList<ReminderAlarm>()
        for (t in tasks) {
            if (t.deleted || t.fields.done) continue
            val due = Dues.parse(t.fields.due, zone)
            t.fields.reminders.forEachIndexed { i, r ->
                val at: Long? = when {
                    r.at != null -> Dues.parse(r.at, zone)?.instant?.toEpochMilliseconds()
                    r.beforeMin != null && due != null -> {
                        val base = due.instant ?: LocalDateTime(due.date, LocalTime(dayHour, 0)).toInstant(zone)
                        (base - r.beforeMin.toLong().minutes).toEpochMilliseconds()
                    }
                    else -> null
                }
                if (at != null && at > nowMillis && at <= end) out += ReminderAlarm(t.localId, i, at, t.fields.title, body(t, zone))
            }
        }
        return out.sortedBy { it.atMillis }.take(limit)
    }

    /** «18:00» for a timed due, else the first line of the notes. */
    fun body(t: LocalTask, zone: TimeZone): String {
        val time = Dues.parse(t.fields.due, zone)?.time
        if (time != null) return (if (time.hour < 10) "0" else "") + time.hour + ":" + (if (time.minute < 10) "0" else "") + time.minute
        return t.fields.notes.lineSequence().firstOrNull().orEmpty().take(120)
    }
}
