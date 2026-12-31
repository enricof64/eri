// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.app.DatePickerDialog
import android.app.TimePickerDialog
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.shared.model.CalendarOption
import io.github.enricof64.eri.shared.model.CalendarPicker
import io.github.enricof64.eri.shared.model.EnrichCandidate
import io.github.enricof64.eri.shared.model.ScheduleCardDto
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.model.ScheduleCardRequest
import io.github.enricof64.eri.shared.model.ScheduleCardState
import io.github.enricof64.eri.shared.model.ScheduleEventEdit
import io.github.enricof64.eri.shared.model.SchedulePhase
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** How long the «Undo» stays after an event was created. */
private const val UNDO_WINDOW_MS = 10_000L

/** Remembers whether the person's switch is on, for a few minutes, so a chat does not ask the server every time. */
internal object ScheduleSwitch {
    private var at = 0L
    private var on = false
    suspend fun enabled(app: MessaggiContainer): Boolean {
        val now = System.currentTimeMillis()
        if (now - at < 5 * 60_000L) return on
        on = try { app.repository.api().messagesProactive().messagesOn } catch (e: CancellationException) { throw e } catch (e: Exception) { false }
        at = now
        return on
    }
    fun forget() { at = 0L }
}

/** Card ids the person ignored, for the life of the process: a failed server «dismiss» must not bring the card back on reopening. */
internal object ScheduleDismissed {
    val ids: MutableSet<String> = java.util.Collections.synchronizedSet(HashSet())
}

/** What went wrong, in words the person can act on (SPEC §362.4). [calendar] is the one the failed try wrote to. */
@Composable
internal fun scheduleErrorText(code: String?, calendar: String): String = when (code) {
    "proactive.calendar_read_only" -> stringResource(Res.string.sched_err_read_only, calendar)
    "proactive.calendar_gone" -> stringResource(Res.string.sched_err_gone, calendar)
    "proactive.calendar_timeout" -> stringResource(Res.string.sched_err_timeout)
    "proactive.calendar_failed" -> stringResource(Res.string.sched_err_failed, calendar)
    "proactive.calendar", "proactive.no_calendar" -> stringResource(Res.string.sched_err_calendar)
    "network" -> stringResource(Res.string.sched_err_network)
    else -> stringResource(Res.string.sched_failed)
}

/** The failures after which writing to THE SAME calendar again cannot work. */
internal fun refusesCalendar(code: String?): Boolean = code == "proactive.calendar_read_only" || code == "proactive.calendar_gone"

/**
 * SPEC §362: the calendar card pinned at the top of a chat. Silent on every problem (switch off, model slow, server down:
 * nothing is shown, never an error). The server is asked only when the last messages pass the on-device filter.
 */
@Composable
fun ScheduleCardTop(app: MessaggiContainer, roomId: String, messages: List<ChatMessage>, isGroup: Boolean, onVisible: (Boolean) -> Unit = {}) {
    val scope = rememberCoroutineScope()
    var state by remember(roomId) { mutableStateOf(ScheduleCardState(dismissed = ScheduleDismissed.ids.toSet())) }
    // The calendars a try was refused on, for this card: greyed out in the confirmation so the same mistake is not repeated.
    var refused by remember(roomId) { mutableStateOf(emptySet<String>()) }
    var lastCalendar by remember(roomId) { mutableStateOf("") }
    val recent = remember(messages) { buildScheduleMessages(messages, System.currentTimeMillis()) }
    val trigger = remember(recent) { scheduleTrigger(recent) }
    LaunchedEffect(roomId, trigger) {
        if (trigger == null) return@LaunchedEffect
        delay(1_500)
        try {
            if (!ScheduleSwitch.enabled(app)) return@LaunchedEffect
            val r = app.repository.api().scheduleCard(ScheduleCardRequest(roomId = roomId, isGroup = isGroup, messages = recent))
            state = state.onServer(r.card)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // silent by design
        }
    }
    val card = state.card
    // the other suggestion cards of the chat give way while this one is on screen (SPEC §362.7: one card at a time)
    val shown = state.visible && card != null
    LaunchedEffect(shown) { onVisible(shown) }
    if (!shown || card == null) return
    val c = BrainTheme.colors
    // SPEC §706: this is a suggestion from ERI, so it wears the ERI card frame (tint, orb, «ERI» label).
    EriCard(Modifier.padding(horizontal = 12.dp, vertical = 6.dp)) {
        when (state.phase) {
            SchedulePhase.Created -> {
                Text(stringResource(Res.string.sched_added), style = BrainType.body, color = c.t1)
                TextButton(onClick = {
                    scope.launch {
                        try { app.repository.api().undoScheduleCard(card.id) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* the event stays; the card closes */ }
                        state = state.onClosed()
                    }
                }) { Text(stringResource(Res.string.sched_undo)) }
                LaunchedEffect(card.id) { delay(UNDO_WINDOW_MS); state = state.onClosed() }
            }
            else -> {
                Text(scheduleLine(card), style = BrainType.body, color = c.t1)
                if (card.excerpt.isNotBlank()) Text("“${card.excerpt}”", style = BrainType.meta, color = c.t3, maxLines = 2)
                if (state.phase == SchedulePhase.Failed) Text(scheduleErrorText(state.errorCode, lastCalendar), style = BrainType.meta, color = c.t3)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    EriCardPrimaryButton(stringResource(Res.string.sched_add), enabled = state.phase != SchedulePhase.Creating) { state = state.onAddTapped() }
                    TextButton(onClick = {
                        val id = card.id
                        ScheduleDismissed.ids.add(id)
                        state = state.onIgnore()
                        scope.launch { try { app.repository.api().dismissScheduleCard(id) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* best effort */ } }
                    }) { Text(stringResource(Res.string.sched_ignore)) }
                }
            }
        }
    }
    if (state.phase == SchedulePhase.Confirming || state.phase == SchedulePhase.Creating) {
        ScheduleConfirmDialog(
            card = card, busy = state.phase == SchedulePhase.Creating,
            onEnrich = { q -> app.repository.api().enrichScheduleCard(card.id, q).candidates },
            error = state.error?.let { scheduleErrorText(state.errorCode, lastCalendar) }, errorCode = state.errorCode, refused = refused,
            onCancel = { state = state.onCancelConfirm() },
            onConfirm = { edit ->
                state = state.onConfirm()
                lastCalendar = edit.calendar.orEmpty()
                scope.launch {
                    try {
                        val uid = app.repository.api().acceptScheduleCard(card.id, edit)
                        state = state.onCreated(uid)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: BrainApiException) {
                        if (e.code == "proactive.already") {
                            // the server already handled it (e.g. a slow create that did succeed): nothing to retry
                            ScheduleDismissed.ids.add(card.id)
                            state = state.onGone()
                        } else {
                            if (refusesCalendar(e.code)) lastCalendar.takeIf { it.isNotBlank() }?.let { refused = refused + it }
                            state = state.onFailed(e.message, if (e.isNetwork) "network" else e.code)
                        }
                    } catch (e: Exception) {
                        state = state.onFailed(e.message ?: "error", "")
                    }
                }
            },
        )
    }
}

/** The one line of the card, localized from the structured fields (the server's Italian `line` is only a fallback). */
@Composable
private fun scheduleLine(card: ScheduleCardDto): String {
    val start = runCatching { OffsetDateTime.parse(card.start) }.getOrNull() ?: return card.line
    val whenText = whenLabel(start)
    val fb = card.freeBusy
    val base = when (fb.state) {
        "free" -> stringResource(Res.string.sched_free, whenText)
        "busy" -> if (fb.source == "work") stringResource(Res.string.sched_busy_work, whenText)
        else stringResource(Res.string.sched_busy, fb.title.ifBlank { stringResource(Res.string.sched_something) }, whenText)
        "overlap" -> stringResource(Res.string.sched_overlap, fb.title.ifBlank { stringResource(Res.string.sched_work_item) }, fb.at, fb.to, whenText)
        else -> stringResource(Res.string.sched_unknown, whenText)
    }
    val extra = buildString {
        if (card.ambiguous) append(" ").append(stringResource(Res.string.sched_ambiguous))
        fb.info.filter { it.kind == "all_day" }.forEach { append(". ").append(stringResource(Res.string.sched_all_day, it.title)) }
        if (card.workUnchecked) append(". ").append(stringResource(Res.string.sched_work_unchecked))
    }
    return base + extra
}

@Composable
private fun whenLabel(start: OffsetDateTime): String {
    val locale = LocalConfiguration.current.locales[0]
    val day = when (relativeDay(start, LocalDate.now())) {
        0 -> stringResource(Res.string.sched_today)
        1 -> stringResource(Res.string.sched_tomorrow)
        2 -> stringResource(Res.string.sched_after_tomorrow)
        else -> start.format(DateTimeFormatter.ofPattern("EEE d MMM", locale))
    }
    return stringResource(Res.string.sched_at, day, start.format(DateTimeFormatter.ofPattern("HH:mm")))
}

private const val PREFS = "eri_schedule"

/** The calendar the person last added an event to (this device), or empty. */
internal fun lastCalendarChoice(context: android.content.Context): String =
    runCatching { context.getSharedPreferences(PREFS, 0).getString("last_calendar", "").orEmpty() }.getOrDefault("")

internal fun rememberCalendarChoice(context: android.content.Context, name: String) {
    if (name.isNotBlank()) runCatching { context.getSharedPreferences(PREFS, 0).edit().putString("last_calendar", name).apply() }
}

/** The final, editable confirmation: title, day, time, calendar and Busy/Free. Nothing is created before its button. */
@Composable
private fun ScheduleConfirmDialog(
    card: ScheduleCardDto, busy: Boolean, error: String?, errorCode: String?, refused: Set<String>,
    onEnrich: suspend (String) -> List<EnrichCandidate>, onCancel: () -> Unit, onConfirm: (ScheduleEventEdit) -> Unit) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val locale = LocalConfiguration.current.locales[0]
    val c = BrainTheme.colors
    val start0 = remember(card.id) { OffsetDateTime.parse(card.start) }
    val end0 = remember(card.id) { runCatching { OffsetDateTime.parse(card.end) }.getOrNull() }
    var title by remember(card.id) { mutableStateOf(card.title) }
    var slot by remember(card.id) { mutableStateOf(start0 to (end0 ?: start0.plusHours(1))) }
    // Older servers send only the names (all writable); a newer one every own calendar, read-only ones included.
    val options = remember(card.id) { card.calendarOptions.ifEmpty { card.calendars.map { CalendarOption(it) } } }
    val choices = remember(card.id, refused) { CalendarPicker.choices(options, refused, listOf(card.calendar, lastCalendarChoice(context))) }
    var calendar by remember(card.id) { mutableStateOf(choices.selected) }
    var free by remember(card.id) { mutableStateOf(false) }
    var place by remember(card.id) { mutableStateOf(card.place) }
    var notes by remember(card.id) { mutableStateOf("") }
    // «Completa con ERI»: a suggestion for Place and Notes, shown here to be edited; nothing is created by it.
    var lastNotes by remember(card.id) { mutableStateOf("") }
    var looking by remember(card.id) { mutableStateOf(false) }
    var others by remember(card.id) { mutableStateOf(emptyList<EnrichCandidate>()) }
    var enrichMsg by remember(card.id) { mutableStateOf<StringResource?>(null) }
    fun apply(c: EnrichCandidate) {
        place = c.place
        // the person's own notes are never overwritten: only an empty field, or the previous suggestion, is replaced
        notes = if (notes.isBlank() || notes == lastNotes) c.notes else notes + "\n\n" + c.notes
        lastNotes = c.notes
    }
    // A calendar refusal is a gentle hint under the picker, not a red error.
    val calendarProblem = error != null && (refusesCalendar(errorCode) || errorCode?.startsWith("proactive.calendar") == true || errorCode == "proactive.no_calendar")
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        shape = RoundedCornerShape(Radii.sheet),
        title = { Text(stringResource(Res.string.sched_confirm_title), style = BrainType.cardTitle, color = c.t1) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedTextField(
                    value = title, onValueChange = { title = it.take(120) }, label = { Text(stringResource(Res.string.sched_field_title)) },
                    singleLine = true, shape = RoundedCornerShape(Radii.field), modifier = Modifier.fillMaxWidth(),
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    AssistChip(onClick = {
                        val s = slot.first
                        DatePickerDialog(context, { _, y, m, d ->
                            val (a, b) = shiftSlot(slot.first, slot.second, LocalDate.of(y, m + 1, d), slot.first.hour, slot.first.minute); slot = a to b
                        }, s.year, s.monthValue - 1, s.dayOfMonth).show()
                    }, label = { Text(slot.first.format(DateTimeFormatter.ofPattern("EEE d MMM", locale))) })
                    AssistChip(onClick = {
                        val s = slot.first
                        TimePickerDialog(context, { _, h, min ->
                            val (a, b) = shiftSlot(slot.first, slot.second, slot.first.toLocalDate(), h, min); slot = a to b
                        }, s.hour, s.minute, true).show()
                    }, label = { Text(slot.first.format(DateTimeFormatter.ofPattern("HH:mm"))) })
                }
                if (error != null && !calendarProblem) Text(error, style = BrainType.meta, color = c.rose)
                CalendarPickerField(choices, calendar, hint = if (calendarProblem) error else null) { calendar = it }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(Res.string.sched_field_show_as), style = BrainType.meta, color = c.t3)
                    FilterChip(selected = !free, onClick = { free = false }, label = { Text(stringResource(Res.string.sched_opt_busy)) })
                    FilterChip(selected = free, onClick = { free = true }, label = { Text(stringResource(Res.string.sched_opt_free)) })
                }
                OutlinedTextField(
                    value = place, onValueChange = { place = it.take(200) }, label = { Text(stringResource(Res.string.sched_field_place)) },
                    singleLine = true, shape = RoundedCornerShape(Radii.field), modifier = Modifier.fillMaxWidth(),
                )
                TextButton(
                    enabled = !busy && !looking && (place.isNotBlank() || title.isNotBlank()),
                    onClick = {
                        looking = true; enrichMsg = null
                        scope.launch {
                            try {
                                val found = onEnrich(place.ifBlank { title })
                                if (found.isEmpty()) enrichMsg = Res.string.sched_enrich_none else { apply(found.first()); others = found.drop(1) }
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                enrichMsg = Res.string.sched_enrich_failed
                            } finally {
                                looking = false
                            }
                        }
                    },
                ) { Text(stringResource(if (looking) Res.string.sched_enriching else Res.string.sched_enrich)) }
                Text(enrichMsg?.let { stringResource(it) } ?: stringResource(Res.string.sched_enrich_hint), style = BrainType.meta, color = c.t3)
                others.forEach { o ->
                    TextButton(onClick = { apply(o); others = emptyList() }) { Text(stringResource(Res.string.sched_enrich_other, o.label.ifBlank { o.place }), maxLines = 1) }
                }
                OutlinedTextField(
                    value = notes, onValueChange = { notes = it.take(800) }, label = { Text(stringResource(Res.string.sched_field_notes)) },
                    minLines = 2, maxLines = 5, shape = RoundedCornerShape(Radii.field), modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            Button(
                enabled = !busy && title.isNotBlank() && calendar.isNotBlank() && choices.usable.any { it.name == calendar },
                onClick = {
                    rememberCalendarChoice(context, calendar)
                    onConfirm(ScheduleEventEdit(title.trim(), slot.first.toString(), slot.second.toString(), calendar.ifBlank { null }, free, place.trim(), notes.trim().ifBlank { null }))
                },
            ) { Text(stringResource(Res.string.sched_confirm_add)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}
