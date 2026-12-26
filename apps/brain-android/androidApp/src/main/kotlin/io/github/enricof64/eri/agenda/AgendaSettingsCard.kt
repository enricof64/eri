// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.agenda

import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import org.jetbrains.compose.resources.getString
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import android.Manifest
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.agenda.AgendaPlan
import io.github.enricof64.eri.shared.agenda.AgendaPrefs
import io.github.enricof64.eri.shared.net.AgendaApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

// Monday-first, in the device locale
private fun dayLabel(i: Int, loc: Locale): String = java.time.DayOfWeek.of(i + 1).getDisplayName(java.time.format.TextStyle.NARROW, loc).uppercase(loc)
private fun dayName(i: Int, loc: Locale): String = java.time.DayOfWeek.of(i + 1).getDisplayName(java.time.format.TextStyle.FULL, loc)
private val SECTION_LABELS = mapOf(
    "events" to Res.string.agenda_sec_events, "work" to Res.string.agenda_sec_work, "tasks" to Res.string.agenda_sec_tasks, "weather" to Res.string.agenda_sec_weather,
    "dinner" to Res.string.agenda_sec_dinner, "shopping" to Res.string.agenda_sec_shopping, "mail" to Res.string.agenda_sec_mail, "reminders" to Res.string.agenda_sec_reminders, "sleep" to Res.string.agenda_sec_sleep,
)

/**
 * Profili → «ERI Agenda»: the morning brief (on/off, time, days, sections) and
 * the phone's work calendar (permission asked here, after a one-line
 * explanation; the calendars to read are ticked here and stay on the phone).
 */
@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
fun AgendaSettingsCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val s = remember { AgendaSettings.get(ctx) }
    val rev by s.changes.collectAsStateWithLifecycle()
    val profiles by ctx.container.profiles.state.collectAsStateWithLifecycle()
    val profile = (if (s.profileId != null) profiles.profiles.firstOrNull { it.id == s.profileId } else null) ?: profiles.active
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf<AgendaPrefs?>(null) }
    var problem by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var rationale by remember { mutableStateOf(false) }
    var picking by remember { mutableStateOf(false) }
    var timing by remember { mutableStateOf(false) }
    var reload by remember { mutableIntStateOf(0) }

    suspend fun api(): AgendaApi? = AgendaSettings.api(ctx, profile)

    fun mirror(p: AgendaPrefs) {
        server = p
        s.time = p.time
        s.days = p.days
        AgendaWork.ensure(ctx)
    }

    fun update(block: suspend AgendaApi.() -> AgendaPrefs) {
        scope.launch {
            busy = true
            try {
                val a = api() ?: throw BrainApiException(0, "profile", getString(Res.string.agenda_no_profile))
                if (s.profileId == null) s.profileId = profile?.id
                mirror(a.block())
                problem = null
            } catch (e: BrainApiException) {
                problem = e.message
            } finally { busy = false }
        }
    }

    LaunchedEffect(profile?.id, reload) {
        server = null
        problem = null
        try {
            val a = api() ?: run { problem = getString(Res.string.agenda_no_profile_cap); return@LaunchedEffect }
            mirror(a.prefs())
        } catch (e: BrainApiException) {
            problem = if (e.status == 404) getString(Res.string.agenda_server_missing) else e.message
        }
    }

    val askPerm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) picking = true
    }

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.CalendarMonth, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(Res.string.agenda_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        stringResource(Res.string.agenda_blurb),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            if (rev < 0) return@Column
            val p = server
            if (p == null) {
                Status(problem ?: stringResource(Res.string.agenda_loading), if (problem != null) (stringResource(Res.string.agenda_retry) to { reload++ }) else null)
                return@Column
            }
            Toggle(stringResource(Res.string.agenda_morning), stringResource(Res.string.agenda_morning_sub), p.enabled == true, !busy) { on ->
                update { updatePrefs(enabled = on) }
            }
            Status(stringResource(Res.string.agenda_time, p.time, p.window.from, p.window.to), stringResource(Res.string.agenda_change) to { timing = true })
            Text(stringResource(Res.string.agenda_days), style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                (0..6).forEach { i ->
                    val label = dayLabel(i, androidx.compose.ui.text.intl.Locale.current.platformLocale)
                    val on = i in p.days
                    FilterChip(
                        selected = on, enabled = !busy,
                        onClick = { update { updatePrefs(days = if (on) p.days - i else (p.days + i).sorted()) } },
                        label = { Text(label) },
                    )
                }
            }
            Text(
                p.days.joinToString(", ") { dayName(it, androidx.compose.ui.text.intl.Locale.current.platformLocale) }.ifBlank { stringResource(Res.string.agenda_no_days) },
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Text(stringResource(Res.string.agenda_include), style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                p.allSections.forEach { sec ->
                    val on = sec in p.sections
                    FilterChip(
                        selected = on, enabled = !busy,
                        onClick = { update { updatePrefs(sections = if (on) p.sections - sec else p.allSections.filter { it in p.sections || it == sec }) } },
                        label = { Text(SECTION_LABELS[sec]?.let { stringResource(it) } ?: sec) },
                    )
                }
            }
            val phoneOn = s.phoneUpload && p.phoneCalendar
            Toggle(
                stringResource(Res.string.agenda_phone_cal),
                stringResource(Res.string.agenda_phone_cal_sub),
                phoneOn, !busy,
            ) { on ->
                if (on) {
                    if (PhoneCalendars.canRead(ctx)) picking = true else rationale = true
                } else {
                    s.phoneUpload = false
                    update { updatePrefs(phoneCalendar = false) }
                }
            }
            if (phoneOn) {
                val names = remember(rev) { PhoneCalendars.list(ctx).filter { it.id in s.calendarIds }.map { it.name } }
                Status(stringResource(Res.string.agenda_calendars, names.joinToString(", ").ifBlank { stringResource(Res.string.agenda_none) }), stringResource(Res.string.agenda_pick) to { picking = true })
                val last = s.lastUploadAt.takeIf { it > 0 }?.let { SimpleDateFormat("EEE d MMM HH:mm", androidx.compose.ui.text.intl.Locale.current.platformLocale).format(Date(it)) }
                Status(
                    (s.lastUploadResult ?: stringResource(Res.string.agenda_no_send)) + (last?.let { " · $it" } ?: ""),
                    stringResource(Res.string.agenda_send_now) to { AgendaWork.uploadSoon(ctx) },
                )
                if (p.phone.present) Status(pluralStringResource(Res.plurals.agenda_on_server, p.phone.count, p.phone.count), null)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(enabled = !busy, onClick = {
                    scope.launch {
                        busy = true
                        problem = try {
                            api()?.brief(send = true)
                            getString(Res.string.agenda_sent)
                        } catch (e: BrainApiException) { e.message } finally { busy = false }
                    }
                }) { Text(stringResource(Res.string.agenda_send_brief)) }
            }
            problem?.let { Status(it, null) }
        }
    }

    if (rationale) {
        AlertDialog(
            onDismissRequest = { rationale = false },
            title = { Text(stringResource(Res.string.agenda_phone_title)) },
            text = {
                Text(
                    stringResource(Res.string.agenda_rationale),
                )
            },
            confirmButton = {
                TextButton(onClick = { rationale = false; askPerm.launch(Manifest.permission.READ_CALENDAR) }) { Text(stringResource(Res.string.action_continue)) }
            },
            dismissButton = { TextButton(onClick = { rationale = false }) { Text(stringResource(Res.string.action_not_now)) } },
        )
    }

    if (picking) {
        val all = remember { PhoneCalendars.list(ctx) }
        var chosen by remember { mutableStateOf(s.calendarIds) }
        AlertDialog(
            onDismissRequest = { picking = false },
            title = { Text(stringResource(Res.string.agenda_which)) },
            text = {
                Column(Modifier.heightIn(max = 420.dp).verticalScroll(rememberScrollState())) {
                    if (all.isEmpty()) Text(stringResource(Res.string.agenda_none_visible))
                    Text(
                        stringResource(Res.string.agenda_only_these, assistantLabel()),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    all.forEach { c ->
                        val on = c.id in chosen
                        Row(
                            Modifier.fillMaxWidth().clickable(role = Role.Checkbox) { chosen = if (on) chosen - c.id else chosen + c.id },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(checked = on, onCheckedChange = null)
                            Column(Modifier.padding(start = Space.sm)) {
                                Text(c.name, style = MaterialTheme.typography.bodyMedium)
                                if (c.account.isNotBlank()) {
                                    Text(c.account, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(enabled = chosen.isNotEmpty(), onClick = {
                    picking = false
                    s.calendarIds = chosen
                    s.phoneUpload = true
                    if (s.profileId == null) s.profileId = profile?.id
                    update { updatePrefs(phoneCalendar = true) }
                }) { Text(stringResource(Res.string.action_save)) }
            },
            dismissButton = { TextButton(onClick = { picking = false }) { Text(stringResource(Res.string.action_cancel)) } },
        )
    }

    if (timing) {
        val p = server
        val m0 = AgendaPlan.minuteOfDay(p?.time) ?: (8 * 60 + 30)
        val st = rememberTimePickerState(initialHour = m0 / 60, initialMinute = m0 % 60, is24Hour = true)
        val lo = AgendaPlan.minuteOfDay(p?.window?.from) ?: 360
        val hi = AgendaPlan.minuteOfDay(p?.window?.to) ?: 660
        val pickedMin = st.hour * 60 + st.minute
        AlertDialog(
            onDismissRequest = { timing = false },
            title = { Text(stringResource(Res.string.agenda_time_title)) },
            text = {
                Column {
                    TimePicker(state = st)
                    if (pickedMin !in lo..hi) {
                        Text(stringResource(Res.string.agenda_choose_between, p?.window?.from.orEmpty(), p?.window?.to.orEmpty()), color = MaterialTheme.colorScheme.error)
                    }
                }
            },
            confirmButton = {
                TextButton(enabled = pickedMin in lo..hi, onClick = {
                    timing = false
                    val hhmm = "%02d:%02d".format(Locale.ROOT, st.hour, st.minute)
                    update { updatePrefs(time = hhmm) }
                }) { Text(stringResource(Res.string.action_save)) }
            },
            dismissButton = { TextButton(onClick = { timing = false }) { Text(stringResource(Res.string.action_cancel)) } },
        )
    }
}

@Composable
private fun Toggle(title: String, subtitle: String, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

@Composable
private fun Status(text: String, action: Pair<String, () -> Unit>?) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
        action?.let { (label, onClick) -> OutlinedButton(onClick = onClick) { Text(label) } }
    }
}
