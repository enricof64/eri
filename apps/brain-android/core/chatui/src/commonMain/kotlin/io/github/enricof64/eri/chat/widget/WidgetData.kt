// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.widget

import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Today
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.Serializable
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.atStartOfDayIn
import kotlinx.datetime.format.DateTimeComponents
import kotlinx.datetime.minus
import kotlinx.datetime.parse
import kotlinx.datetime.toInstant
import kotlinx.datetime.toLocalDateTime
import kotlinx.serialization.json.Json
import kotlin.time.Clock
import kotlin.time.Instant

/**
 * The data of the home-screen widgets, without Android: what «Oggi» shows
 * (next events, tasks due, tonight's dinner) and the agents of «ERI rapido».
 * Stored as JSON in a key-value store so the widgets draw instantly, and
 * refreshed from the server when stale.
 */

private val WidgetJson = Json { ignoreUnknownKeys = true; encodeDefaults = true }

/** A tiny key-value store (SharedPreferences in the app, a map in tests). */
interface WidgetStore {
    fun get(key: String): String?
    fun put(key: String, value: String?)
}

// ── «ERI rapido»: the agents ────────────────────────────────────────────────

@Serializable
data class WidgetAgent(val id: String, val name: String, val emoji: String? = null)

@Serializable
data class WidgetAgents(val profileId: String? = null, val agents: List<WidgetAgent> = emptyList()) {
    companion object {
        /** The widget shows at most three. */
        const val MAX = 3
        const val KEY = "quick.agents"

        fun of(profileId: String, agents: List<ChatAgent>) = WidgetAgents(
            profileId,
            agents.take(MAX).map { WidgetAgent(it.id, it.name.ifBlank { "Agent" }, it.emoji?.takeIf { e -> e.isNotBlank() }) },
        )

        fun encode(w: WidgetAgents): String = WidgetJson.encodeToString(serializer(), w)

        fun decode(s: String?): WidgetAgents =
            s?.let { runCatching { WidgetJson.decodeFromString(serializer(), it) }.getOrNull() } ?: WidgetAgents()
    }
}

// ── «Oggi» ──────────────────────────────────────────────────────────────────

/** An event line: [time] "07:30" (null = all day). */
@Serializable
data class GlanceEvent(val title: String, val time: String? = null, val startMs: Long = 0)

@Serializable
data class GlanceTask(val title: String, val overdue: Boolean = false)

/**
 * What «Oggi» draws. [dinner]: null = unknown (no ERI Chef, or the server is
 * older), "" = nothing planned. [failed]: the last refresh did not reach the
 * server (the data shown is the previous one, if any).
 */
@Serializable
data class TodayGlance(
    val date: String,
    val events: List<GlanceEvent> = emptyList(),
    val tasks: List<GlanceTask> = emptyList(),
    val tasksMore: Int = 0,
    val dinner: String? = null,
    val updatedAt: Long = 0,
    val profileId: String? = null,
    val failed: Boolean = false,
    val noProfile: Boolean = false,
) {
    companion object {
        fun encode(g: TodayGlance): String = WidgetJson.encodeToString(serializer(), g)
        fun decode(s: String?): TodayGlance? = s?.let { runCatching { WidgetJson.decodeFromString(serializer(), it) }.getOrNull() }
    }
}

/** Where «Oggi» reads from: `/v1/app/today` and `/v1/agenda/tonight` of the active profile. */
interface TodaySource {
    /** The active profile's id; null = none (onboarding not done, logged out). */
    fun profileId(): String?
    suspend fun today(): Today
    /** Tonight's dinner; null when unknown (no chef connector, older server). */
    suspend fun dinner(): String?
}

class TodayWidgetRepository(
    private val source: TodaySource,
    private val store: WidgetStore,
    private val now: () -> Long = { Clock.System.now().toEpochMilliseconds() },
    private val zone: TimeZone = TimeZone.currentSystemDefault(),
) {
    /** What is stored for the active profile (another profile's data is never shown). */
    fun cached(): TodayGlance? = TodayGlance.decode(store.get(KEY))?.takeIf { it.profileId == source.profileId() }

    /**
     * Fresh data: the cache when it is younger than [FRESH_MS] and of today
     * (unless [force]), else the server; a failure keeps the cached data,
     * marked [TodayGlance.failed].
     */
    suspend fun load(force: Boolean = false): TodayGlance {
        val pid = source.profileId() ?: return TodayGlance(date = today(), noProfile = true).also { store.put(KEY, null) }
        val c = cached()
        val t = now()
        if (!force && c != null && !c.failed && c.date == today() && t - c.updatedAt < FRESH_MS) return c
        return try {
            val today = source.today()
            val dinner = try { source.dinner() } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            summarize(today, dinner, t, zone).copy(profileId = pid).also { store.put(KEY, TodayGlance.encode(it)) }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            (c ?: TodayGlance(date = today(), profileId = pid)).copy(failed = true)
        }
    }

    private fun today() = Instant.fromEpochMilliseconds(now()).toLocalDateTime(zone).date.toString()

    companion object {
        const val KEY = "today.glance"
        /** The widget asks again after this (and at every system update, every 30 min). */
        const val FRESH_MS = 15L * 60 * 1000
        const val MAX_EVENTS = 3
        const val MAX_TASKS = 3

        /**
         * Today's events not over yet (all-day ones first), then tasks overdue
         * or due today; dinner as given.
         */
        fun summarize(t: Today, dinner: String?, nowMs: Long, zone: TimeZone): TodayGlance {
            val day = Instant.fromEpochMilliseconds(nowMs).toLocalDateTime(zone).date
            val events = t.events.value.orEmpty().mapNotNull { e -> eventLine(e, day, nowMs, zone) }
                .sortedWith(compareBy<GlanceEvent>({ it.time != null }, { it.startMs }))
            val tasks = t.tasks.value
            val overdue = tasks?.overdue.orEmpty().map { GlanceTask(it.title, overdue = true) }
            val dueToday = tasks?.dueSoon.orEmpty()
                .filter { it.dueDate?.let { d -> runCatching { LocalDate.parse(d.take(10)) <= day }.getOrDefault(false) } == true }
                .map { GlanceTask(it.title) }
            val due = (overdue + dueToday).filter { it.title.isNotBlank() }.distinctBy { it.title }
            return TodayGlance(
                date = day.toString(),
                events = events.take(MAX_EVENTS),
                tasks = due.take(MAX_TASKS),
                tasksMore = (due.size - MAX_TASKS).coerceAtLeast(0),
                dinner = dinner?.trim(),
                updatedAt = nowMs,
            )
        }

        /** null = not today or already over. */
        fun eventLine(e: CalendarEvent, day: LocalDate, nowMs: Long, zone: TimeZone): GlanceEvent? {
            val title = e.summary.trim().ifEmpty { return null }
            if (e.allDay || isDateOnly(e.start)) {
                val start = parseDate(e.start) ?: return null
                // all-day `end` is exclusive (the day after)
                val end = parseDate(e.end)?.minus(1, DateTimeUnit.DAY)?.takeIf { it >= start } ?: start
                return if (day in start..end) GlanceEvent(title, null, start.atStartOfDayIn(zone).toEpochMilliseconds()) else null
            }
            val start = parseInstant(e.start, zone) ?: return null
            val end = parseInstant(e.end, zone) ?: start
            if (end.at.toEpochMilliseconds() < nowMs) return null
            if (start.local.date != day && !(start.local.date < day && end.local.date >= day)) return null
            val label = if (start.local.date < day) "00:00" else hhmm(start.local)
            return GlanceEvent(title, label, start.at.toEpochMilliseconds())
        }

        private fun hhmm(t: LocalDateTime) = t.hour.toString().padStart(2, '0') + ":" + t.minute.toString().padStart(2, '0')

        private fun isDateOnly(s: String) = s.length == 10 && s[4] == '-' && s[7] == '-'

        private fun parseDate(s: String): LocalDate? = runCatching { LocalDate.parse(s.take(10)) }.getOrNull()

        private val NO_SECONDS = Regex("^(\\d{4}-\\d{2}-\\d{2}[Tt]\\d{2}:\\d{2})(Z|z|[+-]\\d{2}:\\d{2})$")

        /** `java.time` read «…T07:30Z» (no seconds); kotlinx-datetime asks for them. */
        private fun withSeconds(iso: String): String = NO_SECONDS.matchEntire(iso)?.let { it.groupValues[1] + ":00" + it.groupValues[2] } ?: iso

        /** An instant and its wall clock in the user's zone. */
        private class Zoned(val at: Instant, val local: LocalDateTime)

        /** «2026-10-13T15:30:00+02:00» (or a space for the T) as the instant it names; without an offset, the wall clock of [zone]. */
        private fun parseInstant(s: String, zone: TimeZone): Zoned? {
            if (s.isBlank()) return null
            val iso = s.replace(" ", "T")
            val at = runCatching { Instant.parse(withSeconds(iso), DateTimeComponents.Formats.ISO_DATE_TIME_OFFSET) }.getOrNull()
                ?: runCatching { LocalDateTime.parse(iso).toInstant(zone) }.getOrNull()
                ?: return null
            return Zoned(at, at.toLocalDateTime(zone))
        }
    }
}
