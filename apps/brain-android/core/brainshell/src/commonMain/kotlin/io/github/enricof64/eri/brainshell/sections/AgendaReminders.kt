// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.agenda_reminders_blurb
import io.github.enricof64.eri.brainshell.resources.agenda_reminders_denied
import io.github.enricof64.eri.brainshell.resources.agenda_reminders_title
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.agenda_reminder_allday
import io.github.enricof64.eri.brainshell.resources.agenda_reminder_at
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import org.jetbrains.compose.resources.getString

/** One local notification for an Agenda event (SPEC §472). [atEpochSec] is when it fires. */
data class PlannedReminder(
    val id: String,
    val atEpochSec: Long,
    val title: String,
    /** Local start time `HH:mm`; null = all-day. */
    val hhmm: String? = null,
    val location: String? = null,
    /** The notification text; filled in by [AgendaReminders] (it needs the language's strings). */
    val body: String = "",
)

/**
 * Which Agenda events get a notification and when (pure, tested in `AgendaReminderPlanTest`): [LEAD_MIN] minutes before a timed event, at
 * [ALL_DAY_MINUTE] of the day for an all-day one; only the future, the next [HORIZON_DAYS] days, at most [MAX] (iOS keeps 64 pending per
 * app, and this app has no other local notifications).
 */
object AgendaReminderPlan {
    const val LEAD_MIN = 15
    const val ALL_DAY_MINUTE = 8 * 60
    const val HORIZON_DAYS = 14
    const val MAX = 30
    const val ID_PREFIX = "agenda:"

    fun plan(events: List<CalendarEvent>, nowEpochSec: Long, zone: TimeZone): List<PlannedReminder> =
        events.mapNotNull { e ->
            val m = AgendaMath.moment(e.start) { zone } ?: return@mapNotNull null
            val startTotal = m.day * 1440 + (if (e.allDay) ALL_DAY_MINUTE else m.minute)
            val fireTotal = startTotal - (if (e.allDay) 0 else LEAD_MIN)
            val day = fireTotal.floorDiv(1440L)
            val minute = fireTotal.mod(1440L).toInt()
            val (y, mo, d) = AgendaMath.ymd(day)
            val at = LocalDateTime(y, mo, d, minute / 60, minute % 60).toInstant(zone).epochSeconds
            if (at <= nowEpochSec) return@mapNotNull null
            val hhmm = if (e.allDay) null else "${(m.minute / 60).toString().padStart(2, '0')}:${(m.minute % 60).toString().padStart(2, '0')}"
            PlannedReminder(ID_PREFIX + e.uid.ifBlank { e.summary } + ":" + e.start, at, e.summary.ifBlank { "·" }, hhmm, e.location?.takeIf { it.isNotBlank() })
        }.sortedBy { it.atEpochSec }.distinctBy { it.id }.take(MAX)
}

/** The phone's notification centre, as the Agenda reminders need it (iOS: `UNUserNotificationCenter`; no entitlement, no Apple account). */
interface AgendaReminderPlatform {
    suspend fun allowed(): Boolean
    suspend fun requestPermission(): Boolean
    /** Removes every pending notification whose id starts with [AgendaReminderPlan.ID_PREFIX], then schedules [items]. */
    suspend fun replace(items: List<PlannedReminder>)
    fun nowEpochSec(): Long
    fun zone(): TimeZone = TimeZone.currentSystemDefault()
}

/**
 * Agenda reminders on iOS (SPEC §472): the person turns them on in Settings (this phone only: it is a notification permission, not a
 * server setting); then every time the app comes to the front the next two weeks of the server's calendars are read again and the
 * notifications are re-planned. Local only: nothing is pushed, so an event that changes on another device is picked up on the next
 * open (the same limit as ERI Task's reminders; real push is SPEC 4xx on the paid account).
 */
class AgendaReminders(
    private val backend: SectionsBackend,
    private val platform: AgendaReminderPlatform,
    private val prefs: KeyValueStorage?,
    private val today: () -> String,
) {
    private val _enabled = MutableStateFlow(prefs?.getString(KEY) == "1")
    val enabled: StateFlow<Boolean> = _enabled.asStateFlow()
    private val _denied = MutableStateFlow(false)
    /** True when the person turned it on but the system refused notifications. */
    val denied: StateFlow<Boolean> = _denied.asStateFlow()

    suspend fun setEnabled(on: Boolean) {
        if (!on) {
            prefs?.putString(KEY, "0"); _enabled.value = false; _denied.value = false
            runCatching { platform.replace(emptyList()) }
            return
        }
        val ok = platform.allowed() || platform.requestPermission()
        _denied.value = !ok
        _enabled.value = ok
        prefs?.putString(KEY, if (ok) "1" else "0")
        if (ok) refresh()
    }

    /** Plans again from the server's calendar; a failure (offline) keeps the notifications already scheduled. */
    suspend fun refresh() {
        if (!_enabled.value) return
        if (!platform.allowed()) { _denied.value = true; return }
        _denied.value = false
        val from = today()
        val fromDay = SectionDates.epochDay(from) ?: return
        val to = SectionDates.fromEpochDay(fromDay + AgendaReminderPlan.HORIZON_DAYS)
        val events = runCatching { backend.calendar(from, to) }.getOrNull() ?: return
        val allDay = getString(Res.string.agenda_reminder_allday)
        val items = AgendaReminderPlan.plan(events, platform.nowEpochSec(), platform.zone()).map { r ->
            val line = if (r.hhmm == null) allDay else getString(Res.string.agenda_reminder_at, r.hhmm)
            r.copy(body = listOfNotNull(line, r.location).joinToString(" · "))
        }
        runCatching { platform.replace(items) }
    }

    private companion object { const val KEY = "brain.agenda_reminders" }
}

/** The Settings card of the Agenda reminders: a switch (this phone only) and, when the system refuses notifications, why nothing arrives. */
@Composable
internal fun AgendaRemindersCard(reminders: AgendaReminders) {
    val c = BrainTheme.colors
    val on by reminders.enabled.collectAsState()
    val denied by reminders.denied.collectAsState()
    val scope = rememberCoroutineScope()
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.agenda_reminders_title), style = BrainType.cardTitle, color = c.t1)
                Text(stringResource(Res.string.agenda_reminders_blurb, AgendaReminderPlan.LEAD_MIN), style = BrainType.bodySmall, color = c.t2)
            }
            Switch(checked = on, onCheckedChange = { v -> scope.launch { reminders.setEnabled(v) } })
        }
        if (denied) Text(stringResource(Res.string.agenda_reminders_denied), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(top = 8.dp))
    }
}
