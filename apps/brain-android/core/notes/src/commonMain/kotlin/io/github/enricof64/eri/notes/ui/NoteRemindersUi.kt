// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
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
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.reminders.NoteReminders
import io.github.enricof64.eri.notes.reminders.PendingReminder
import io.github.enricof64.eri.notes.reminders.ReminderAdded
import io.github.enricof64.eri.notes.reminders.ReminderPlan
import io.github.enricof64.eri.notes.reminders.ReminderRemoved
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.datetime.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime
import org.jetbrains.compose.resources.stringResource

/** «hh:mm» of [epoch] (seconds) in the phone's zone. */
internal fun clockText(epoch: Long, zone: TimeZone = TimeZone.currentSystemDefault()): String {
    val t = Instant.fromEpochSeconds(epoch).toLocalDateTime(zone)
    return t.hour.toString().padStart(2, '0') + ":" + t.minute.toString().padStart(2, '0')
}

/**
 * «Remind me» (Android: `NoteReminderDialog`): three quick choices, a date and time of your own, and the reminders already set for the
 * note, each with «Cancel». The notification fires on THIS phone; with a connection it is also saved on the server (SPEC §410).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun NoteReminderDialog(
    reminders: NoteReminders,
    localId: String,
    remoteId: Long?,
    title: String,
    online: Boolean,
    now: () -> Long,
    dates: NoteDates,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    var list by remember { mutableStateOf<List<PendingReminder>>(emptyList()) }
    var reload by remember { mutableIntStateOf(0) }
    var busy by remember { mutableStateOf(false) }
    var notice by remember { mutableStateOf<ReminderNotice?>(null) }
    var stage by remember { mutableStateOf(Stage.LIST) }
    var pickedDay by remember { mutableStateOf<Triple<Int, Int, Int>?>(null) }
    LaunchedEffect(reload) { list = reminders.listFor(localId, remoteId) }

    fun add(at: Long) {
        if (at < now() + 60) { notice = ReminderNotice.Past; return }
        busy = true
        scope.launch {
            notice = try {
                val r = reminders.add(localId, remoteId, title, at, online)
                when {
                    r.serverError != null -> ReminderNotice.Error(r.serverError)
                    !r.alertsAllowed -> ReminderNotice.Denied
                    r.onServer -> ReminderNotice.OnServer
                    else -> ReminderNotice.PhoneOnly
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                ReminderNotice.Error(e.message ?: e::class.simpleName.orEmpty())
            }
            busy = false
            reload++
        }
    }

    fun cancel(id: String) {
        busy = true
        scope.launch {
            notice = when (val r = reminders.remove(id, online)) {
                ReminderRemoved.Ok -> null
                ReminderRemoved.NeedsServer -> ReminderNotice.NeedsServer
                is ReminderRemoved.Failed -> ReminderNotice.Error(r.error)
            }
            busy = false
            reload++
        }
    }

    when (stage) {
        Stage.DATE -> {
            val state = rememberDatePickerState(initialSelectedDateMillis = (now() + 3_600) * 1000)
            DatePickerDialog(
                onDismissRequest = { stage = Stage.LIST },
                confirmButton = {
                    TextButton(onClick = {
                        val ms = state.selectedDateMillis
                        if (ms != null) {
                            // the picker answers midnight UTC of the chosen day: read the date in UTC, then use it in the phone's zone
                            val d = Instant.fromEpochMilliseconds(ms).toLocalDateTime(TimeZone.UTC).date
                            pickedDay = Triple(d.year, d.monthNumber, d.dayOfMonth)
                            stage = Stage.TIME
                        }
                    }, enabled = state.selectedDateMillis != null) { Text(stringResource(Res.string.remind_next)) }
                },
                dismissButton = { TextButton(onClick = { stage = Stage.LIST }) { Text(stringResource(Res.string.cancel)) } },
            ) { DatePicker(state) }
            return
        }
        Stage.TIME -> {
            val time = rememberTimePickerState(initialHour = 9, initialMinute = 0, is24Hour = true)
            AlertDialog(
                onDismissRequest = { stage = Stage.LIST },
                containerColor = c.s1,
                title = { Text(stringResource(Res.string.remind_pick)) },
                text = { TimePicker(time) },
                confirmButton = {
                    TextButton(onClick = {
                        val (y, m, d) = pickedDay ?: return@TextButton
                        stage = Stage.LIST
                        add(ReminderPlan.at(TimeZone.currentSystemDefault(), y, m, d, time.hour, time.minute))
                    }) { Text(stringResource(Res.string.save)) }
                },
                dismissButton = { TextButton(onClick = { stage = Stage.LIST }) { Text(stringResource(Res.string.cancel)) } },
            )
            return
        }
        Stage.LIST -> Unit
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.s1,
        title = { Text(stringResource(Res.string.remind_me)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(Res.string.remind_body), style = BrainType.bodySmall, color = c.t2)
                ReminderPlan.presets(now(), TimeZone.currentSystemDefault()).forEach { (preset, at) ->
                    TextButton(onClick = { add(at) }, enabled = !busy) {
                        Text(stringResource(when (preset) {
                            ReminderPlan.Preset.IN_AN_HOUR -> Res.string.remind_in_an_hour
                            ReminderPlan.Preset.THIS_EVENING -> Res.string.remind_this_evening
                            ReminderPlan.Preset.TOMORROW_MORNING -> Res.string.remind_tomorrow
                        }))
                    }
                }
                TextButton(onClick = { stage = Stage.DATE }, enabled = !busy) { Text(stringResource(Res.string.remind_pick)) }
                if (list.isNotEmpty()) {
                    Text(stringResource(Res.string.remind_set), style = BrainType.label, color = c.t2)
                    list.forEach { r ->
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(dates.shortDate(r.at, withYear = false) + " · " + clockText(r.at), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                            TextButton(onClick = { cancel(r.id) }, enabled = !busy) { Text(stringResource(Res.string.remind_cancel)) }
                        }
                    }
                }
                notice?.let { n ->
                    Text(
                        when (n) {
                            ReminderNotice.OnServer -> stringResource(Res.string.remind_set_server)
                            ReminderNotice.PhoneOnly -> stringResource(Res.string.remind_set_phone)
                            ReminderNotice.Denied -> stringResource(Res.string.remind_denied)
                            ReminderNotice.NeedsServer -> stringResource(Res.string.remind_needs_server)
                            ReminderNotice.Past -> stringResource(Res.string.remind_past)
                            is ReminderNotice.Error -> stringResource(Res.string.remind_error, n.message)
                        },
                        style = BrainType.bodySmall,
                        color = if (n is ReminderNotice.Error || n == ReminderNotice.Denied || n == ReminderNotice.NeedsServer || n == ReminderNotice.Past) c.rose else c.t2,
                    )
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.remind_close)) } },
    )
}

private enum class Stage { LIST, DATE, TIME }

private sealed interface ReminderNotice {
    data object OnServer : ReminderNotice
    data object PhoneOnly : ReminderNotice
    data object Denied : ReminderNotice
    data object NeedsServer : ReminderNotice
    data object Past : ReminderNotice
    data class Error(val message: String) : ReminderNotice
}
