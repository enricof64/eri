// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ui

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.notes.NotesContainer
import io.github.enricof64.eri.notes.R
import io.github.enricof64.eri.shared.net.PersonPrefsApi
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.longOrNull
import java.text.DateFormat
import java.time.ZonedDateTime
import java.util.Calendar
import java.util.Date

/** A reminder of a note on the server (SPEC brain-assist §188.2). */
data class NoteReminder(val id: String, val at: Long)

/** «Ricordamelo»: the quick choices and the server's list. Pure, unit-tested. */
object NoteReminderPlan {
    enum class Preset { IN_AN_HOUR, THIS_EVENING, TOMORROW_MORNING }

    /** The quick choices from [now] (epoch seconds): «stasera» only while there is time before 18:00. */
    fun presets(now: ZonedDateTime): List<Pair<Preset, Long>> = buildList {
        add(Preset.IN_AN_HOUR to now.plusHours(1).withSecond(0).withNano(0).toEpochSecond())
        val evening = now.withHour(18).withMinute(0).withSecond(0).withNano(0)
        if (now.isBefore(evening.minusMinutes(30))) add(Preset.THIS_EVENING to evening.toEpochSecond())
        add(Preset.TOMORROW_MORNING to now.plusDays(1).withHour(9).withMinute(0).withSecond(0).withNano(0).toEpochSecond())
    }

    fun parse(d: JsonObject): List<NoteReminder> = ((d["reminders"] as? JsonArray) ?: JsonArray(emptyList()))
        .mapNotNull { it as? JsonObject }
        .mapNotNull { o ->
            val id = (o["id"] as? JsonPrimitive)?.takeIf { it.isString }?.content ?: return@mapNotNull null
            val at = (o["at"] as? JsonPrimitive)?.longOrNull ?: return@mapNotNull null
            NoteReminder(id, at)
        }.sortedBy { it.at }
}

@Composable
fun NoteReminderDialog(app: NotesContainer, remoteId: Long, title: String, online: Boolean, onDismiss: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var list by remember { mutableStateOf<List<NoteReminder>?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var reload by remember { mutableIntStateOf(0) }
    var busy by remember { mutableStateOf(false) }

    suspend fun api(): PersonPrefsApi? {
        val p = app.profiles.state.value.active ?: return null
        val token = app.profiles.token(p.id) ?: return null
        return PersonPrefsApi(p.serverUrl, token, app.http)
    }

    fun act(block: suspend PersonPrefsApi.() -> Unit) {
        busy = true
        scope.launch {
            error = try {
                api()?.block(); null
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                e.message ?: e::class.simpleName
            }
            busy = false
            reload++
        }
    }

    LaunchedEffect(remoteId, reload, online) {
        if (!online) return@LaunchedEffect
        runCatching { api()?.noteReminders(remoteId) }
            .onSuccess { d -> list = d?.let(NoteReminderPlan::parse).orEmpty() }
            .onFailure { e -> if (e is CancellationException) throw e; error = e.message }
    }

    fun add(at: Long) = act { addNoteReminder(remoteId, title, at) }

    fun pickCustom() {
        val cal = Calendar.getInstance().apply { add(Calendar.HOUR_OF_DAY, 1) }
        DatePickerDialog(ctx, { _, y, m, d ->
            TimePickerDialog(ctx, { _, hh, mm ->
                val c = Calendar.getInstance().apply { set(y, m, d, hh, mm, 0); set(Calendar.MILLISECOND, 0) }
                add(c.timeInMillis / 1000)
            }, cal.get(Calendar.HOUR_OF_DAY), 0, true).show()
        }, cal.get(Calendar.YEAR), cal.get(Calendar.MONTH), cal.get(Calendar.DAY_OF_MONTH)).apply {
            datePicker.minDate = System.currentTimeMillis()
        }.show()
    }

    val c = BrainTheme.colors
    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = c.s1,
        title = { Text(stringResource(R.string.remind_me)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                if (!online) {
                    Text(stringResource(R.string.remind_offline), style = MaterialTheme.typography.bodySmall, color = c.t2)
                    return@Column
                }
                Text(stringResource(R.string.remind_body), style = MaterialTheme.typography.bodySmall, color = c.t2)
                NoteReminderPlan.presets(ZonedDateTime.now()).forEach { (preset, at) ->
                    TextButton(onClick = { add(at) }, enabled = !busy) {
                        Text(when (preset) {
                            NoteReminderPlan.Preset.IN_AN_HOUR -> stringResource(R.string.remind_in_an_hour)
                            NoteReminderPlan.Preset.THIS_EVENING -> stringResource(R.string.remind_this_evening)
                            NoteReminderPlan.Preset.TOMORROW_MORNING -> stringResource(R.string.remind_tomorrow)
                        })
                    }
                }
                TextButton(onClick = ::pickCustom, enabled = !busy) { Text(stringResource(R.string.remind_pick)) }
                val rows = list
                if (rows != null && rows.isNotEmpty()) {
                    Text(stringResource(R.string.remind_set), style = MaterialTheme.typography.titleSmall)
                    rows.forEach { r ->
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(r.at * 1000)),
                                style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                            TextButton(onClick = { act { deleteNoteReminder(r.id) } }, enabled = !busy) {
                                Text(stringResource(R.string.remind_cancel))
                            }
                        }
                    }
                }
                error?.let { Text(stringResource(R.string.remind_error, it), style = MaterialTheme.typography.bodySmall, color = c.rose) }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.remind_close)) } },
    )
}
