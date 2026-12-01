// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.briefing

import io.github.enricof64.eri.brainshell.news.NewsKv
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import kotlinx.coroutines.CancellationException
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.atTime
import kotlinx.datetime.toInstant
import kotlinx.datetime.toLocalDateTime
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlin.time.Instant

/**
 * The «Briefing» of the «ERI Brain» widget (SPEC §177), without Android: the
 * cached day, when to fetch it again, when the widget must be redrawn, and
 * which view (Briefing or news) a compact widget shows. Tested on the JVM.
 */

private val BriefingJson = Json { ignoreUnknownKeys = true; encodeDefaults = true }

/** What the widget draws. [failed]: the last fetch did not reach the server (the day shown is the previous one). */
@Serializable
data class BriefingSnapshot(
    val profileId: String? = null,
    val day: AgendaWidgetDay? = null,
    val updatedAt: Long = 0,
    val failed: Boolean = false,
    val noProfile: Boolean = false,
)

/** Where the day comes from: `GET /v1/agenda/widget` of the active profile. */
interface BriefingRemote {
    fun profileId(): String?
    suspend fun day(): AgendaWidgetDay
}

class BriefingRepository(
    private val remote: BriefingRemote,
    private val kv: NewsKv,
    private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
    private val zone: TimeZone = TimeZone.currentSystemDefault(),
) {
    /** The stored day of the active profile (another profile's day is never shown). */
    fun cached(): BriefingSnapshot? {
        val s = kv.get(KEY)?.let { runCatching { BriefingJson.decodeFromString(BriefingSnapshot.serializer(), it) }.getOrNull() }
        return s?.takeIf { it.profileId == remote.profileId() }
    }

    /**
     * The cache while it is fresh, of today and not failed (unless [force]);
     * else the server. A failure keeps the cached day, marked failed.
     */
    suspend fun load(force: Boolean = false): BriefingSnapshot {
        val pid = remote.profileId() ?: return BriefingSnapshot(noProfile = true).also { kv.put(KEY, null) }
        val c = cached()
        val t = now()
        if (!force && c != null && !c.failed && c.day?.date == today() && t - c.updatedAt < FRESH_MS) return c
        return try {
            val s = BriefingSnapshot(profileId = pid, day = remote.day(), updatedAt = t)
            kv.put(KEY, BriefingJson.encodeToString(BriefingSnapshot.serializer(), s))
            s
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            (c ?: BriefingSnapshot(profileId = pid)).copy(failed = true)
        }
    }

    /**
     * Whether the widget must be redrawn to show [s] now: what it would draw
     * ([BriefingView.viewKey]) differs from what was last drawn. Records the
     * new key, so a periodic fetch that changed nothing costs no redraw.
     */
    fun needsRedraw(s: BriefingSnapshot): Boolean {
        val key = BriefingView.viewKey(s, now())
        if (kv.get(DRAWN) == key) return false
        kv.put(DRAWN, key)
        return true
    }

    private fun today() = Instant.fromEpochMilliseconds(now()).toLocalDateTime(zone).date.toString()

    companion object {
        const val KEY = "briefing.snapshot"
        const val DRAWN = "briefing.drawn"
        /** A widget redraw within this re-reads the cache, not the server. */
        const val FRESH_MS = 10L * 60 * 1000
    }
}

/** Pure presentation rules of the Briefing. */
object BriefingView {
    const val MAX_EVENTS_LARGE = 6
    const val MAX_EVENTS_MEDIUM = 3

    /** Events not over yet (ended ones disappear without a fetch). */
    fun upcoming(day: AgendaWidgetDay, nowMs: Long): List<AgendaWidgetEvent> = day.events.filter { !ended(it, nowMs) }

    /** Over: past its end; an event without an end counts 30 minutes. */
    fun ended(e: AgendaWidgetEvent, nowMs: Long): Boolean {
        val end = if (e.endTs > e.startTs) e.endTs else e.startTs + 30 * 60
        return end * 1000 <= nowMs
    }

    /** The next timed event (or the one running), for the 2×2 widget. */
    fun next(day: AgendaWidgetDay, nowMs: Long): AgendaWidgetEvent? =
        upcoming(day, nowMs).firstOrNull { !it.allDay } ?: upcoming(day, nowMs).firstOrNull()

    /** «09:30–10:30», «09:30», «Tutto il giorno». */
    fun whenLabel(e: AgendaWidgetEvent): String = when {
        e.allDay || e.time == null -> "Tutto il giorno"
        e.endTime != null -> "${e.time}–${e.endTime}"
        else -> e.time.orEmpty()
    }

    /** «In corso» while it runs, null otherwise. */
    fun running(e: AgendaWidgetEvent, nowMs: Long): Boolean =
        !e.allDay && e.startTs * 1000 <= nowMs && e.endTs * 1000 > nowMs

    /** «2 task · 1 compleanno · 1 promemoria», null when there is nothing. */
    fun counts(day: AgendaWidgetDay): String? {
        val n = day.tasks.size + day.tasksMore
        return listOfNotNull(
            n.takeIf { it > 0 }?.let { "$it task" },
            day.birthdays.size.takeIf { it > 0 }?.let { if (it == 1) "1 compleanno" else "$it compleanni" },
            day.reminders.size.takeIf { it > 0 }?.let { if (it == 1) "1 promemoria" else "$it promemoria" },
        ).joinToString(" · ").ifBlank { null }
    }

    private val GIORNI = listOf("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
    private val MESI = listOf("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
        "agosto", "settembre", "ottobre", "novembre", "dicembre")

    /** «Venerdì 6 novembre» from "2026-11-06"; the raw text when it is not a date. */
    fun dateTitle(iso: String): String = runCatching {
        val d = LocalDate.parse(iso)
        "${GIORNI[d.dayOfWeek.ordinal].replaceFirstChar { it.uppercase() }} ${d.dayOfMonth} ${MESI[d.monthNumber - 1]}"
    }.getOrDefault(iso)

    /** «Buongiorno» / «Buon pomeriggio» / «Buonasera». */
    fun greeting(now: LocalTime): String = when {
        now.hour < 5 -> "Buonanotte"
        now.hour < 13 -> "Buongiorno"
        now.hour < 18 -> "Buon pomeriggio"
        else -> "Buonasera"
    }

    /** Nothing to show for the day (no event left, no task, no birthday, no reminder). */
    fun isEmpty(day: AgendaWidgetDay, nowMs: Long): Boolean =
        upcoming(day, nowMs).isEmpty() && day.tasks.isEmpty() && day.birthdays.isEmpty() && day.reminders.isEmpty()

    /**
     * Everything the widget draws of [s] at [nowMs]: the agenda fingerprint,
     * the events still to come, tasks, birthdays, reminders, weather, summary,
     * offline. Two equal keys draw the same widget.
     */
    fun viewKey(s: BriefingSnapshot, nowMs: Long): String {
        val d = s.day ?: return "none:${s.noProfile}:${s.failed}"
        return listOf(
            d.date, d.fp,
            upcoming(d, nowMs).joinToString(",") { it.uid + "@" + it.startTs + if (running(it, nowMs)) "*" else "" },
            d.tasks.joinToString(",") { it.title + it.overdue }, d.tasksMore.toString(),
            d.birthdays.joinToString(",") { it.name }, d.reminders.joinToString(",") { it.title },
            d.weather.orEmpty(), d.summary.orEmpty(), d.errors.joinToString(","), s.failed.toString(),
        ).joinToString("|").hashCode().toString(16)
    }

    /** The periodic job does nothing at night (the widget keeps the evening's state). */
    fun quietHours(now: LocalTime): Boolean = now.hour < 6 || now.hour >= 23
}

/** What a compact widget (2×2, medium) shows; the full page shows both. */
enum class WidgetView { BRIEFING, NEWS }

/**
 * Which view is shown: the person's last choice, except in the morning
 * window ([from]–[to], configurable on/off) where the Briefing comes first
 * until they pick something else that morning.
 */
object WidgetViewRule {
    val MORNING_FROM: LocalTime = LocalTime(5, 0)
    val MORNING_TO: LocalTime = LocalTime(11, 0)

    data class State(
        val choice: WidgetView? = null,
        val chosenAtMs: Long = 0,
        val morningAuto: Boolean = true,
    )

    fun effective(s: State, nowMs: Long, zone: TimeZone, from: LocalTime = MORNING_FROM, to: LocalTime = MORNING_TO): WidgetView {
        val now = Instant.fromEpochMilliseconds(nowMs).toLocalDateTime(zone)
        val t = now.time
        if (s.morningAuto && t >= from && t < to) {
            val morningStart = now.date.atTime(from).toInstant(zone).toEpochMilliseconds()
            return if (s.chosenAtMs < morningStart) WidgetView.BRIEFING else s.choice ?: WidgetView.BRIEFING
        }
        return s.choice ?: WidgetView.NEWS
    }
}

/** The view choice, persisted next to the news filter. */
class WidgetViewStore(private val kv: NewsKv, private val now: () -> Long = { kotlin.time.Clock.System.now().toEpochMilliseconds() }) {
    fun state(): WidgetViewRule.State = WidgetViewRule.State(
        choice = kv.get(VIEW)?.let { v -> WidgetView.entries.firstOrNull { it.name == v } },
        chosenAtMs = kv.get(VIEW_AT)?.toLongOrNull() ?: 0,
        morningAuto = kv.get(MORNING_AUTO) != "false",
    )

    fun choose(view: WidgetView) {
        kv.put(VIEW, view.name)
        kv.put(VIEW_AT, now().toString())
    }

    fun setMorningAuto(on: Boolean) = kv.put(MORNING_AUTO, on.toString())

    fun effective(zone: TimeZone = TimeZone.currentSystemDefault()): WidgetView = WidgetViewRule.effective(state(), now(), zone)

    companion object {
        const val VIEW = "widget.view"
        const val VIEW_AT = "widget.view_at"
        const val MORNING_AUTO = "widget.morning_auto"
    }
}
