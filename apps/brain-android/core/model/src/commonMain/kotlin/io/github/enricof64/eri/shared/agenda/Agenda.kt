// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.agenda

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * ERI Agenda (SPEC brain-assist §35): the morning brief's preferences and the
 * phone's work-calendar upload. The calendars ticked on the phone never leave
 * it; only a minimal summary of their events is posted for the next brief.
 */
@Serializable
data class AgendaPrefs(
    val enabled: Boolean? = null,
    val time: String = "08:30",
    val days: List<Int> = AgendaPlan.ALL_DAYS,
    val sections: List<String> = AgendaPlan.SECTIONS,
    @SerialName("phone_calendar") val phoneCalendar: Boolean = false,
    @SerialName("conversation_id") val conversationId: String? = null,
    @SerialName("all_sections") val allSections: List<String> = AgendaPlan.SECTIONS,
    val window: AgendaWindow = AgendaWindow(),
    val phone: PhoneUploadStatus = PhoneUploadStatus(),
    @SerialName("phone_ttl_s") val phoneTtlS: Long = 43_200,
    /** SPEC §56: work-space lines in this personal brief (off by default; absent on older servers). */
    @SerialName("work_in_brief") val workInBrief: Boolean = false,
)

@Serializable
data class AgendaWindow(val from: String = "06:00", val to: String = "11:00")

/** What the server holds from the phone — never the events themselves. */
@Serializable
data class PhoneUploadStatus(
    val present: Boolean = false,
    val count: Int = 0,
    val calendars: List<String> = emptyList(),
    @SerialName("expires_at") val expiresAt: Double? = null,
)

/** The ONLY fields of a phone event that leave the phone. */
@Serializable
data class PhoneEvent(
    val title: String,
    val start: String,
    val end: String? = null,
    @SerialName("all_day") val allDay: Boolean = false,
    val location: String? = null,
    val calendar: String? = null,
)

@Serializable
data class PhoneEventsUpload(
    val events: List<PhoneEvent>,
    val calendars: List<String>,
    @SerialName("ttl_s") val ttlS: Long? = null,
)

/** `GET /v1/agenda/tonight`: tonight’s dinner for the «Oggi» widget (null = no ERI Chef, "" = nothing planned). */
@Serializable
data class AgendaTonight(val date: String = "", val dinner: String? = null)

/**
 * `GET /v1/agenda/widget` (SPEC §177): the day for the «ERI Brain» widget's
 * «Briefing», deterministic. `fp` changes only when TODAY's agenda does
 * (added, moved, renamed, cancelled); ended events are still listed, the
 * phone hides them.
 */
@Serializable
data class AgendaWidgetDay(
    val date: String = "",
    @SerialName("generated_at") val generatedAt: Long = 0,
    val fp: String = "",
    val events: List<AgendaWidgetEvent> = emptyList(),
    val tasks: List<AgendaWidgetTask> = emptyList(),
    @SerialName("tasks_more") val tasksMore: Int = 0,
    val birthdays: List<AgendaWidgetBirthday> = emptyList(),
    val reminders: List<AgendaWidgetReminder> = emptyList(),
    val weather: String? = null,
    /** First line of today's morning brief, when it already ran. */
    val summary: String? = null,
    /** The «ERI Agenda» conversation of today's brief. */
    @SerialName("conversation_id") val conversationId: String? = null,
    /** Sections the server could not read (`events`, `tasks`, …). */
    val errors: List<String> = emptyList(),
)

@Serializable
data class AgendaWidgetEvent(
    val uid: String = "",
    val title: String = "",
    val place: String? = null,
    @SerialName("all_day") val allDay: Boolean = false,
    /** "HH:mm" local (null = all day; "00:00" = started before today). */
    val time: String? = null,
    @SerialName("end_time") val endTime: String? = null,
    @SerialName("start_ts") val startTs: Long = 0,
    @SerialName("end_ts") val endTs: Long = 0,
)

@Serializable
data class AgendaWidgetTask(val id: String = "", val title: String = "", val overdue: Boolean = false, val time: String? = null)

@Serializable
data class AgendaWidgetBirthday(val id: String = "", val name: String = "", val age: Int? = null)

@Serializable
data class AgendaWidgetReminder(val id: String = "", val title: String = "")

@Serializable
data class AgendaBrief(
    val text: String = "",
    val full: String = "",
    val delivered: Boolean = false,
    @SerialName("conversation_id") val conversationId: String? = null,
)

/** Pure rules of the phone side (no Android, no clock: tested on the JVM). */
object AgendaPlan {
    val ALL_DAYS = listOf(0, 1, 2, 3, 4, 5, 6)
    val SECTIONS = listOf("events", "work", "tasks", "weather", "dinner", "shopping", "mail", "reminders", "sleep")

    /** The upload runs this long before the brief, so the server has it in time. */
    const val LEAD_MINUTES = 30
    /** After the brief the upload is useless: the server keeps it at most this long after [time]. */
    const val GRACE_MINUTES = 60
    const val MIN_TTL_S = 600L
    const val MAX_EVENTS = 40

    /** "07:15" -> 435 (minutes of the day); null if malformed. */
    fun minuteOfDay(hhmm: String?): Int? {
        val m = Regex("^([01]\\d|2[0-3]):([0-5]\\d)$").matchEntire(hhmm?.trim() ?: return null) ?: return null
        return m.groupValues[1].toInt() * 60 + m.groupValues[2].toInt()
    }

    /**
     * Minutes from now (weekday 0 = Monday, minute of the day) to the next
     * upload: [LEAD_MINUTES] before the brief, on one of [days]. null when
     * nothing should be scheduled (no day, bad time).
     */
    fun minutesUntilUpload(nowWeekday: Int, nowMinute: Int, time: String, days: List<Int>): Long? {
        val brief = minuteOfDay(time) ?: return null
        val at = brief - LEAD_MINUTES
        val valid = days.filter { it in 0..6 }.toSet()
        if (valid.isEmpty()) return null
        for (ahead in 0..7) {
            val wd = (nowWeekday + ahead) % 7
            val delta = ahead * 1440L + at - nowMinute
            if (wd in valid && delta >= 0) return delta
        }
        return null
    }

    /**
     * Whether an upload running NOW is still useful (before the brief + grace,
     * on a chosen day), and for how long the server should keep it.
     * null = skip this run.
     */
    fun ttlForNow(nowWeekday: Int, nowMinute: Int, time: String, days: List<Int>): Long? {
        val brief = minuteOfDay(time) ?: return null
        if (nowWeekday !in days) return null
        val left = brief + GRACE_MINUTES - nowMinute
        if (left <= 0) return null
        return maxOf(MIN_TTL_S, left * 60L)
    }

    /** Only the ticked calendars (none ticked = none sent); at most [MAX_EVENTS], by start. */
    fun select(events: List<Pair<String, PhoneEvent>>, ticked: Set<String>): List<PhoneEvent> =
        events.filter { it.first in ticked }.map { it.second }.sortedBy { it.start }.take(MAX_EVENTS)
}
