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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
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
import io.github.enricof64.eri.shared.model.ScheduleCardDto
import io.github.enricof64.eri.shared.model.ScheduleCardRequest
import io.github.enricof64.eri.shared.model.ScheduleCardState
import io.github.enricof64.eri.shared.model.ScheduleEventEdit
import io.github.enricof64.eri.shared.model.SchedulePhase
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

/**
 * SPEC §362: the calendar card pinned at the top of a chat. Silent on every problem (switch off, model slow, server down:
 * nothing is shown, never an error). The server is asked only when the last messages pass the on-device filter.
 */
@Composable
fun ScheduleCardTop(app: MessaggiContainer, roomId: String, messages: List<ChatMessage>, isGroup: Boolean) {
    val scope = rememberCoroutineScope()
    var state by remember(roomId) { mutableStateOf(ScheduleCardState()) }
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
    if (!state.visible || card == null) return
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(16.dp)
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 6.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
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
                if (state.phase == SchedulePhase.Failed) Text(stringResource(Res.string.sched_failed), style = BrainType.meta, color = c.t3)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    TextButton(
                        enabled = state.phase != SchedulePhase.Creating,
                        onClick = { state = state.onAddTapped() },
                    ) { Text(stringResource(Res.string.sched_add)) }
                    TextButton(onClick = {
                        val id = card.id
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
            onCancel = { state = state.onCancelConfirm() },
            onConfirm = { edit ->
                state = state.onConfirm()
                scope.launch {
                    try {
                        val uid = app.repository.api().acceptScheduleCard(card.id, edit)
                        state = state.onCreated(uid)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: Exception) {
                        state = state.onFailed(e.message ?: "error")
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

/** The final, editable confirmation: title, day, time, calendar and Busy/Free. Nothing is created before its button. */
@Composable
private fun ScheduleConfirmDialog(card: ScheduleCardDto, busy: Boolean, onCancel: () -> Unit, onConfirm: (ScheduleEventEdit) -> Unit) {
    val context = LocalContext.current
    val locale = LocalConfiguration.current.locales[0]
    val start0 = remember(card.id) { OffsetDateTime.parse(card.start) }
    val end0 = remember(card.id) { runCatching { OffsetDateTime.parse(card.end) }.getOrNull() }
    var title by remember(card.id) { mutableStateOf(card.title) }
    var slot by remember(card.id) { mutableStateOf(start0 to (end0 ?: start0.plusHours(1))) }
    var calendar by remember(card.id) { mutableStateOf(card.calendar.ifBlank { card.calendars.firstOrNull().orEmpty() }) }
    var free by remember(card.id) { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        title = { Text(stringResource(Res.string.sched_confirm_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = title, onValueChange = { title = it.take(120) }, label = { Text(stringResource(Res.string.sched_field_title)) }, singleLine = true)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    TextButton(onClick = {
                        val s = slot.first
                        DatePickerDialog(context, { _, y, m, d ->
                            val (a, b) = shiftSlot(slot.first, slot.second, LocalDate.of(y, m + 1, d), slot.first.hour, slot.first.minute); slot = a to b
                        }, s.year, s.monthValue - 1, s.dayOfMonth).show()
                    }) { Text(slot.first.format(DateTimeFormatter.ofPattern("EEE d MMM", locale))) }
                    TextButton(onClick = {
                        val s = slot.first
                        TimePickerDialog(context, { _, h, min ->
                            val (a, b) = shiftSlot(slot.first, slot.second, slot.first.toLocalDate(), h, min); slot = a to b
                        }, s.hour, s.minute, true).show()
                    }) { Text(slot.first.format(DateTimeFormatter.ofPattern("HH:mm"))) }
                }
                if (card.calendars.isEmpty()) {
                    Text(stringResource(Res.string.sched_no_calendar), style = BrainType.meta)
                } else {
                    TextButton(onClick = { menu = true }) { Text(calendar) }
                    DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                        card.calendars.forEach { name -> DropdownMenuItem(text = { Text(name) }, onClick = { calendar = name; menu = false }) }
                    }
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(stringResource(if (free) Res.string.sched_show_free else Res.string.sched_show_busy), modifier = Modifier.weight(1f))
                    Switch(checked = free, onCheckedChange = { free = it })
                }
            }
        },
        confirmButton = {
            TextButton(
                enabled = !busy && title.isNotBlank() && card.calendars.isNotEmpty(),
                onClick = {
                    onConfirm(ScheduleEventEdit(title.trim(), slot.first.toString(), slot.second.toString(), calendar.ifBlank { null }, free))
                },
            ) { Text(stringResource(Res.string.sched_confirm_add)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}
