package io.github.enricof64.eri.messaggi.ui

import android.app.DatePickerDialog
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.shared.model.CalendarOption
import io.github.enricof64.eri.shared.model.ScheduleCardRequest
import io.github.enricof64.eri.shared.model.SchedulePhase
import io.github.enricof64.eri.shared.model.SuggestionCardState
import io.github.enricof64.eri.shared.model.SuggestionDto
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/**
 * The top slot of a chat (SPEC §362.7): the calendar card has priority; the other suggestion cards (task, important
 * date...) show only while it is not on screen, so there is ONE card at a time.
 */
@Composable
fun SuggestionsTop(app: MessaggiContainer, roomId: String, messages: List<ChatMessage>, isGroup: Boolean) {
    var calendarShown by remember(roomId) { mutableStateOf(false) }
    ScheduleCardTop(app, roomId, messages, isGroup, onVisible = { calendarShown = it })
    SuggestionCardTop(app, roomId, messages, isGroup, blocked = calendarShown)
}

/** Card ids of any suggestion kind the person ignored or finished, for the life of the process. */
internal object SuggestionDismissed {
    val ids: MutableSet<String> = java.util.Collections.synchronizedSet(HashSet())
}

/** Same on-device gate as the calendar card: the switch (and the «more cards» one) must be on. */
internal object SuggestionSwitch {
    private var at = 0L
    private var on = false
    suspend fun enabled(app: MessaggiContainer): Boolean {
        val now = System.currentTimeMillis()
        if (now - at < 5 * 60_000L) return on
        on = try { app.repository.api().messagesProactive().let { it.messagesOn && it.messagesCards } } catch (e: CancellationException) { throw e } catch (e: Exception) { false }
        at = now
        return on
    }
    fun forget() { at = 0L }
}

@Composable
internal fun suggestionErrorText(code: String?, calendar: String): String = when (code) {
    "proactive.tasks_not_linked" -> stringResource(Res.string.sug_err_tasks_unlinked)
    "proactive.task_failed" -> stringResource(Res.string.sug_err_failed)
    else -> scheduleErrorText(code, calendar)
}

@Composable
fun SuggestionCardTop(app: MessaggiContainer, roomId: String, messages: List<ChatMessage>, isGroup: Boolean, blocked: Boolean) {
    val scope = rememberCoroutineScope()
    var state by remember(roomId) { mutableStateOf(SuggestionCardState(dismissed = SuggestionDismissed.ids.toSet())) }
    var refused by remember(roomId) { mutableStateOf(emptySet<String>()) }
    var lastCalendar by remember(roomId) { mutableStateOf("") }
    val recent = remember(messages) { buildScheduleMessages(messages, System.currentTimeMillis()) }
    val trigger = remember(recent) { recent.takeLast(3).joinToString("\n") { it.text }.takeIf { io.github.enricof64.eri.shared.model.SuggestionFilter.matches(it) } }
    val blockedNow by rememberUpdatedState(blocked)
    LaunchedEffect(roomId, trigger) {
        if (trigger == null) return@LaunchedEffect
        delay(3_000)                                   // after the calendar card had its turn
        if (blockedNow) return@LaunchedEffect
        try {
            if (!SuggestionSwitch.enabled(app)) return@LaunchedEffect
            val r = app.repository.api().messageCard(ScheduleCardRequest(roomId = roomId, isGroup = isGroup, messages = recent))
            state = state.onServer(r.card)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // silent by design
        }
    }
    val card = state.card
    if (blocked || !state.visible || card == null) return
    val c = BrainTheme.colors
    EriCard(Modifier.padding(horizontal = 12.dp, vertical = 6.dp)) {
        when (state.phase) {
            SchedulePhase.Created -> {
                Text(suggestionDoneText(card), style = BrainType.body, color = c.t1)
                TextButton(onClick = {
                    scope.launch {
                        try { app.repository.api().undoScheduleCard(card.id) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* it stays; the card closes */ }
                        state = state.onClosed()
                    }
                }) { Text(stringResource(Res.string.sched_undo)) }
                LaunchedEffect(card.id) { delay(10_000L); state = state.onClosed() }
            }
            else -> {
                Text(suggestionLine(card), style = BrainType.body, color = c.t1)
                if (card.excerpt.isNotBlank()) Text("“${card.excerpt}”", style = BrainType.meta, color = c.t3, maxLines = 2)
                if (state.phase == SchedulePhase.Failed) Text(suggestionErrorText(state.errorCode, lastCalendar), style = BrainType.meta, color = c.t3)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    EriCardPrimaryButton(suggestionActionLabel(card), enabled = state.phase != SchedulePhase.Creating) { state = state.onAddTapped() }
                    TextButton(onClick = {
                        val id = card.id
                        SuggestionDismissed.ids.add(id)
                        state = state.onIgnore()
                        scope.launch { try { app.repository.api().dismissScheduleCard(id) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* best effort */ } }
                    }) { Text(stringResource(Res.string.sched_ignore)) }
                }
            }
        }
    }
    if (state.phase == SchedulePhase.Confirming || state.phase == SchedulePhase.Creating) {
        SuggestionConfirmDialog(
            card = card, busy = state.phase == SchedulePhase.Creating,
            error = state.error?.let { suggestionErrorText(state.errorCode, lastCalendar) }, refused = refused,
            onCancel = { state = state.onCancelConfirm() },
            onConfirm = { edits ->
                state = state.onConfirm()
                lastCalendar = edits["calendar"].orEmpty()
                scope.launch {
                    try {
                        val uid = app.repository.api().acceptSuggestion(card.id, edits)
                        state = state.onCreated(uid)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: BrainApiException) {
                        if (e.code == "proactive.already") {
                            SuggestionDismissed.ids.add(card.id)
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

private fun dayLabel(iso: String, locale: java.util.Locale): String =
    runCatching { LocalDate.parse(iso.take(10)).format(DateTimeFormatter.ofPattern("EEE d MMM yyyy", locale)) }.getOrDefault(iso)

private fun dueLabel(iso: String, locale: java.util.Locale): String {
    if (iso.length <= 10) return dayLabel(iso, locale)
    return runCatching { OffsetDateTime.parse(iso).format(DateTimeFormatter.ofPattern("EEE d MMM HH:mm", locale)) }.getOrDefault(iso)
}

/** The one line of the card, localized from [SuggestionDto.kind] and its fields (the server's Italian `line` is only a fallback). */
@Composable
internal fun suggestionLine(card: SuggestionDto): String {
    val locale = LocalConfiguration.current.locales[0]
    val f = card.fields
    return when (card.kind) {
        "task" -> if (f["due"].isNullOrBlank()) stringResource(Res.string.sug_task_line, f["title"].orEmpty())
        else stringResource(Res.string.sug_task_line_due, f["title"].orEmpty(), dueLabel(f["due"].orEmpty(), locale))
        "date" -> stringResource(
            if (f["recurring"] == "true") Res.string.sug_date_line_yearly else Res.string.sug_date_line,
            f["title"].orEmpty(), dayLabel(f["date"].orEmpty(), locale),
        )
        else -> card.line
    }
}

@Composable
internal fun suggestionActionLabel(card: SuggestionDto): String = when (card.kind) {
    "task" -> stringResource(Res.string.sug_add_task)
    "date" -> stringResource(Res.string.sched_add)
    else -> stringResource(Res.string.sug_do)
}

@Composable
internal fun suggestionDoneText(card: SuggestionDto): String = when (card.kind) {
    "task" -> stringResource(Res.string.sug_added_task)
    "date" -> stringResource(Res.string.sched_added)
    else -> stringResource(Res.string.sug_done)
}

/** A labelled outlined button with a caret that lists the person's calendars; read-only ones are greyed with the reason. */
@Composable
internal fun CalendarPickerField(options: List<CalendarOption>, calendar: String, refused: Set<String>, onPick: (String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    if (options.isEmpty()) {
        Text(stringResource(Res.string.sched_no_calendar), style = BrainType.meta)
        return
    }
    Text(stringResource(Res.string.sched_field_calendar), style = BrainType.meta, color = BrainTheme.colors.t3)
    OutlinedButton(onClick = { menu = true }, modifier = Modifier.fillMaxWidth()) {
        Text(calendar, modifier = Modifier.weight(1f), maxLines = 1)
        Text("▾")
    }
    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
        options.forEach { o ->
            val no = !o.writable || o.name in refused
            DropdownMenuItem(
                text = {
                    Text(when {
                        o.reason == "subscribed" -> stringResource(Res.string.sched_cal_subscribed, o.name)
                        no -> stringResource(Res.string.sched_cal_refused, o.name)
                        else -> o.name
                    })
                },
                enabled = !no, onClick = { onPick(o.name); menu = false },
            )
        }
    }
}

/** The editable confirmation of a suggestion. Nothing is written before its button. */
@Composable
private fun SuggestionConfirmDialog(
    card: SuggestionDto, busy: Boolean, error: String?, refused: Set<String>,
    onCancel: () -> Unit, onConfirm: (Map<String, String>) -> Unit,
) {
    val context = LocalContext.current
    val locale = LocalConfiguration.current.locales[0]
    val f = card.fields
    var title by remember(card.id) { mutableStateOf(f["title"].orEmpty()) }
    var day by remember(card.id) { mutableStateOf(if (card.kind == "date") f["date"].orEmpty() else f["due"].orEmpty()) }
    var notes by remember(card.id) { mutableStateOf(f["notes"].orEmpty()) }
    var yearly by remember(card.id) { mutableStateOf(f["recurring"] == "true") }
    val options = remember(card.id) { card.calendarOptions.ifEmpty { card.calendars.map { CalendarOption(it) } } }
    var calendar by remember(card.id) { mutableStateOf(card.calendar.ifBlank { options.firstOrNull { it.writable }?.name.orEmpty() }) }
    val isDate = card.kind == "date"
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        title = { Text(stringResource(if (isDate) Res.string.sug_confirm_date_title else Res.string.sug_confirm_task_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = title, onValueChange = { title = it.take(120) }, label = { Text(stringResource(Res.string.sched_field_title)) }, singleLine = true)
                Text(stringResource(if (isDate) Res.string.sug_field_date else Res.string.sug_field_due), style = BrainType.meta, color = BrainTheme.colors.t3)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedButton(onClick = {
                        val d = runCatching { LocalDate.parse(day.take(10)) }.getOrDefault(LocalDate.now())
                        DatePickerDialog(context, { _, y, m, dd ->
                            // a time the card carried is kept; only the day changes
                            val picked = LocalDate.of(y, m + 1, dd).toString()
                            day = if (day.length > 10) picked + day.substring(10) else picked
                        }, d.year, d.monthValue - 1, d.dayOfMonth).show()
                    }) { Text(if (day.isBlank()) stringResource(Res.string.sug_no_due) else dueLabel(day, locale)) }
                    if (!isDate && day.isNotBlank()) TextButton(onClick = { day = "" }) { Text(stringResource(Res.string.sug_clear_due)) }
                }
                if (isDate) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(selected = !yearly, onClick = { yearly = false }, label = { Text(stringResource(Res.string.sug_once)) })
                        FilterChip(selected = yearly, onClick = { yearly = true }, label = { Text(stringResource(Res.string.sug_every_year)) })
                    }
                    CalendarPickerField(options, calendar, refused) { calendar = it }
                } else {
                    OutlinedTextField(value = notes, onValueChange = { notes = it.take(400) }, label = { Text(stringResource(Res.string.sched_field_notes)) }, minLines = 2, maxLines = 4)
                }
                if (error != null) Text(error, style = BrainType.meta, color = BrainTheme.colors.rose)
            }
        },
        confirmButton = {
            TextButton(
                enabled = !busy && title.isNotBlank() && (!isDate || (day.isNotBlank() && calendar.isNotBlank() && calendar !in refused)),
                onClick = {
                    onConfirm(
                        if (isDate) mapOf("title" to title.trim(), "date" to day.take(10), "recurring" to yearly.toString(), "calendar" to calendar)
                        else mapOf("title" to title.trim(), "due" to day, "notes" to notes.trim()),
                    )
                },
            ) { Text(stringResource(Res.string.sched_confirm_add)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}
