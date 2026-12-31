// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.app.DatePickerDialog
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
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
import android.app.TimePickerDialog
import io.github.enricof64.eri.shared.model.CalendarChoices
import io.github.enricof64.eri.shared.model.CalendarOption
import io.github.enricof64.eri.shared.model.CalendarPicker
import io.github.enricof64.eri.shared.model.EnrichCandidate
import io.github.enricof64.eri.shared.model.ScheduleCardRequest
import io.github.enricof64.eri.shared.model.SchedulePhase
import io.github.enricof64.eri.shared.model.SuggestionCardState
import io.github.enricof64.eri.shared.model.SuggestionDto
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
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
fun SuggestionsTop(app: MessaggiContainer, roomId: String, messages: List<ChatMessage>, isGroup: Boolean, roomName: String = "", onDraftReply: () -> Unit = {}) {
    var calendarShown by remember(roomId) { mutableStateOf(false) }
    var suggestionShown by remember(roomId) { mutableStateOf(false) }
    ScheduleCardTop(app, roomId, messages, isGroup, onVisible = { calendarShown = it })
    SuggestionCardTop(app, roomId, messages, isGroup, blocked = calendarShown, roomName = roomName, onVisible = { suggestionShown = it })
    // the reply suggestion is the humblest card: it shows only when no other one does
    if (!calendarShown && !suggestionShown && !isGroup) ReplySuggestionCard(app, messages, onDraftReply)
}

/** «X asked …: want a draft?» (SPEC §362.10): decided on the phone, opens the existing draft panel; never sends. */
@Composable
private fun ReplySuggestionCard(app: MessaggiContainer, messages: List<ChatMessage>, onDraftReply: () -> Unit) {
    var on by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { on = SuggestionSwitch.enabled(app) }
    var tick by remember { mutableStateOf(0) }
    val q = remember(messages, tick) { unansweredQuestion(messages, System.currentTimeMillis()) }
    val key = q?.let { "reply:${it.eventId}" }
    if (!on || q == null || key == null || key in SuggestionDismissed) return
    val c = BrainTheme.colors
    EriCard(Modifier.padding(horizontal = 12.dp, vertical = 6.dp)) {
        Text(stringResource(Res.string.sug_reply_line), style = BrainType.body, color = c.t1)
        Text("“${q.body.take(160)}”", style = BrainType.meta, color = c.t3, maxLines = 2)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            EriCardPrimaryButton(stringResource(Res.string.sug_reply_draft)) { SuggestionDismissed.add(key); tick++; onDraftReply() }
            TextButton(onClick = { SuggestionDismissed.add(key); tick++ }) { Text(stringResource(Res.string.sched_ignore)) }
        }
    }
}

/**
 * Card ids of any suggestion kind the person ignored or finished. Kept on the phone (the last [MAX] ids,
 * oldest dropped first) so an ignored card does not come back after the app restarts.
 */
internal object SuggestionDismissed {
    private const val MAX = 200
    private const val PREFS = "messaggi_suggestions_dismissed"
    private const val KEY = "ids"
    private val order = java.util.LinkedHashSet<String>()
    private var prefs: android.content.SharedPreferences? = null

    /** Called once from the Application: loads what was ignored before the last restart. */
    @Synchronized fun init(context: android.content.Context) {
        if (prefs != null) return
        val p = context.applicationContext.getSharedPreferences(PREFS, android.content.Context.MODE_PRIVATE)
        prefs = p
        order.addAll(p.getString(KEY, "").orEmpty().split('\n').filter { it.isNotBlank() }.takeLast(MAX))
    }

    @Synchronized fun add(id: String) {
        order.remove(id)
        order.add(id)
        while (order.size > MAX) order.remove(order.first())
        prefs?.edit()?.putString(KEY, order.joinToString("\n"))?.apply()
    }

    @Synchronized fun toSet(): Set<String> = order.toSet()

    @Synchronized operator fun contains(id: String): Boolean = id in order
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
    "proactive.task_failed", "proactive.crm_failed", "proactive.place_failed" -> stringResource(Res.string.sug_err_failed)
    "proactive.crm_unavailable" -> stringResource(Res.string.sug_err_crm_unavailable)
    "proactive.contact_ambiguous" -> stringResource(Res.string.sug_err_contact_ambiguous)
    "proactive.event_changed" -> stringResource(Res.string.sug_err_event_changed)
    "proactive.event_gone" -> stringResource(Res.string.sug_err_event_gone)
    "proactive.email" -> stringResource(Res.string.sug_err_email)
    "proactive.birthday" -> stringResource(Res.string.sug_err_birthday)
    else -> scheduleErrorText(code, calendar)
}

@Composable
fun SuggestionCardTop(
    app: MessaggiContainer, roomId: String, messages: List<ChatMessage>, isGroup: Boolean, blocked: Boolean, roomName: String = "",
    onVisible: (Boolean) -> Unit = {},
) {
    val scope = rememberCoroutineScope()
    var state by remember(roomId) { mutableStateOf(SuggestionCardState(dismissed = SuggestionDismissed.toSet())) }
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
            val r = app.repository.api().messageCard(ScheduleCardRequest(roomId = roomId, isGroup = isGroup, messages = recent, roomName = roomName))
            state = state.onServer(r.card)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // silent by design
        }
    }
    val card = state.card
    val shown = !blocked && state.visible && card != null
    LaunchedEffect(shown) { onVisible(shown) }
    if (!shown || card == null) return
    val c = BrainTheme.colors
    val context = LocalContext.current
    val linkOpener = rememberLinkOpener()
    EriCard(Modifier.padding(horizontal = 12.dp, vertical = 6.dp)) {
        when (state.phase) {
            SchedulePhase.Created -> {
                Text(suggestionDoneText(card), style = BrainType.body, color = c.t1)
                if (card.undoable) TextButton(onClick = {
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
                    if (card.kind == "place") {
                        // the primary action is read-only: open the place in the maps app; saving it is the second button
                        EriCardPrimaryButton(stringResource(Res.string.sug_open_maps)) { openInMaps(linkOpener, card.fields["place"].orEmpty()) }
                        TextButton(enabled = state.phase != SchedulePhase.Creating, onClick = { state = state.onAddTapped() }) { Text(suggestionActionLabel(card)) }
                    } else {
                        EriCardPrimaryButton(suggestionActionLabel(card), enabled = state.phase != SchedulePhase.Creating) { state = state.onAddTapped() }
                    }
                    TextButton(onClick = {
                        val id = card.id
                        SuggestionDismissed.add(id)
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
            onEnrich = { q -> app.repository.api().enrichScheduleCard(card.id, q).candidates },
            onCancel = { state = state.onCancelConfirm() },
            onConfirm = { edits ->
                state = state.onConfirm()
                lastCalendar = edits["calendar"].orEmpty()
                scope.launch {
                    try {
                        val done = app.repository.api().acceptSuggestion(card.id, edits)
                        state = state.onCreated(done.eventUid, done.undoable)
                    } catch (e: CancellationException) {
                        throw e
                    } catch (e: BrainApiException) {
                        if (e.code == "proactive.already") {
                            SuggestionDismissed.add(card.id)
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
        "move" -> stringResource(Res.string.sug_move_line, f["title"].orEmpty(), dueLabel(card.after["start"].orEmpty(), locale))
        "contact" -> stringResource(Res.string.sug_contact_line, f["name"].orEmpty())
        "place" -> stringResource(Res.string.sug_place_line, f["place"].orEmpty())
        else -> card.line
    }
}

/** A geo: query opens the person's chosen maps app (or the in-app chooser); OpenStreetMap on the web when nothing resolves `geo:`. */
internal fun openInMaps(opener: LinkOpener, place: String) {
    val q = android.net.Uri.encode(place)
    opener("geo:0,0?q=$q", "https://www.openstreetmap.org/search?query=$q")
}

@Composable
internal fun suggestionActionLabel(card: SuggestionDto): String = when (card.kind) {
    "task" -> stringResource(Res.string.sug_add_task)
    "date" -> stringResource(Res.string.sched_add)
    "move" -> stringResource(Res.string.sug_move)
    "contact" -> stringResource(Res.string.sug_save_contact)
    "place" -> stringResource(Res.string.sug_save_place)
    else -> stringResource(Res.string.sug_do)
}

@Composable
internal fun suggestionDoneText(card: SuggestionDto): String = when (card.kind) {
    "task" -> stringResource(Res.string.sug_added_task)
    "date" -> stringResource(Res.string.sched_added)
    "move" -> stringResource(Res.string.sug_moved)
    "contact" -> stringResource(Res.string.sug_saved_contact)
    "place" -> stringResource(Res.string.sug_saved_place)
    else -> stringResource(Res.string.sug_done)
}

/**
 * The calendar selector: one readable field (colour dot, name, small account line) opening a list of the calendars that can be
 * written to. Read-only and helper calendars are not offered ([CalendarPicker]); [hint] is a short inline note (not an error).
 */
@Composable
internal fun CalendarPickerField(choices: CalendarChoices, calendar: String, hint: String? = null, onPick: (String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Text(stringResource(Res.string.sched_field_calendar), style = BrainType.meta, color = BrainTheme.colors.t3)
    if (choices.usable.isEmpty()) {
        Text(stringResource(Res.string.sched_no_calendar), style = BrainType.meta)
        choices.disabled.forEach { o ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CalendarDot(o, 0.4f)
                Text(stringResource(if (o.reason == "subscribed") Res.string.sched_cal_subscribed else Res.string.sched_cal_refused, o.name),
                    style = BrainType.meta, color = BrainTheme.colors.t3)
            }
        }
        return
    }
    val cur = choices.usable.firstOrNull { it.name == calendar } ?: choices.usable.first()
    Box {
        OutlinedButton(onClick = { menu = true }, modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp), shape = RoundedCornerShape(Radii.field)) {
            CalendarRow(cur, showAccount = true, Modifier.weight(1f))
            Text("▾")
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            choices.usable.forEach { o ->
                DropdownMenuItem(
                    text = { CalendarRow(o, showAccount = true, Modifier.fillMaxWidth()) },
                    onClick = { onPick(o.name); menu = false },
                )
            }
        }
    }
    if (hint != null) Text(hint, style = BrainType.meta, color = BrainTheme.colors.t2)
}

@Composable
private fun CalendarDot(o: CalendarOption, alpha: Float = 1f) {
    Box(Modifier.size(12.dp).clip(CircleShape).background(Color(CalendarPicker.dotColor(o)).copy(alpha = alpha)))
}

@Composable
private fun CalendarRow(o: CalendarOption, showAccount: Boolean, modifier: Modifier) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        CalendarDot(o)
        Column {
            Text(o.name, maxLines = 1, style = BrainType.body, color = BrainTheme.colors.t1)
            if (showAccount && o.account.isNotBlank()) Text(o.account, maxLines = 1, style = BrainType.meta, color = BrainTheme.colors.t3)
        }
    }
}

/** The editable confirmation of a suggestion. Nothing is written before its button. */
@Composable
private fun SuggestionConfirmDialog(
    card: SuggestionDto, busy: Boolean, error: String?, refused: Set<String>,
    onEnrich: suspend (String) -> List<EnrichCandidate>,
    onCancel: () -> Unit, onConfirm: (Map<String, String>) -> Unit,
) {
    when (card.kind) {
        "move" -> { MoveDialog(card, busy, error, onCancel, onConfirm); return }
        "contact" -> { ContactDialog(card, busy, error, onCancel, onConfirm); return }
        "place" -> { PlaceDialog(card, busy, error, onEnrich, onCancel, onConfirm); return }
    }
    val context = LocalContext.current
    val locale = LocalConfiguration.current.locales[0]
    val f = card.fields
    var title by remember(card.id) { mutableStateOf(f["title"].orEmpty()) }
    var day by remember(card.id) { mutableStateOf(if (card.kind == "date") f["date"].orEmpty() else f["due"].orEmpty()) }
    var notes by remember(card.id) { mutableStateOf(f["notes"].orEmpty()) }
    var yearly by remember(card.id) { mutableStateOf(f["recurring"] == "true") }
    val options = remember(card.id) { card.calendarOptions.ifEmpty { card.calendars.map { CalendarOption(it) } } }
    val choices = remember(card.id, refused) { CalendarPicker.choices(options, refused, listOf(card.calendar, lastCalendarChoice(context))) }
    var calendar by remember(card.id) { mutableStateOf(choices.selected) }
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
                    CalendarPickerField(choices, calendar) { calendar = it }
                } else {
                    OutlinedTextField(value = notes, onValueChange = { notes = it.take(400) }, label = { Text(stringResource(Res.string.sched_field_notes)) }, minLines = 2, maxLines = 4)
                }
                if (error != null) Text(error, style = BrainType.meta, color = BrainTheme.colors.rose)
            }
        },
        confirmButton = {
            TextButton(
                enabled = !busy && title.isNotBlank() && (!isDate || (day.isNotBlank() && calendar.isNotBlank() && choices.usable.any { it.name == calendar })),
                onClick = {
                    onConfirm(
                        if (isDate) { rememberCalendarChoice(context, calendar); mapOf("title" to title.trim(), "date" to day.take(10), "recurring" to yearly.toString(), "calendar" to calendar) }
                        else mapOf("title" to title.trim(), "due" to day, "notes" to notes.trim()),
                    )
                },
            ) { Text(stringResource(Res.string.sched_confirm_add)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}

/** Contact details to keep in the address book: every value editable, nothing sent before «Salva». */
@Composable
private fun ContactDialog(card: SuggestionDto, busy: Boolean, error: String?, onCancel: () -> Unit, onConfirm: (Map<String, String>) -> Unit) {
    val f = card.fields
    var name by remember(card.id) { mutableStateOf(f["name"].orEmpty()) }
    var phone by remember(card.id) { mutableStateOf(f["phone"].orEmpty()) }
    var email by remember(card.id) { mutableStateOf(f["email"].orEmpty()) }
    var address by remember(card.id) { mutableStateOf(f["address"].orEmpty()) }
    var birthday by remember(card.id) { mutableStateOf(f["birthday"].orEmpty()) }
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        title = { Text(stringResource(Res.string.sug_confirm_contact_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = name, onValueChange = { name = it.take(60) }, label = { Text(stringResource(Res.string.sug_field_name)) }, singleLine = true)
                OutlinedTextField(value = phone, onValueChange = { phone = it.take(30) }, label = { Text(stringResource(Res.string.sug_field_phone)) }, singleLine = true)
                OutlinedTextField(value = email, onValueChange = { email = it.take(120) }, label = { Text(stringResource(Res.string.sug_field_email)) }, singleLine = true)
                OutlinedTextField(value = address, onValueChange = { address = it.take(160) }, label = { Text(stringResource(Res.string.sug_field_address)) }, minLines = 1, maxLines = 3)
                OutlinedTextField(value = birthday, onValueChange = { birthday = it.take(10) }, label = { Text(stringResource(Res.string.sug_field_birthday)) }, singleLine = true)
                Text(stringResource(Res.string.sug_contact_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                if (error != null) Text(error, style = BrainType.meta, color = BrainTheme.colors.rose)
            }
        },
        confirmButton = {
            TextButton(
                enabled = !busy && name.isNotBlank() && (phone.isNotBlank() || email.isNotBlank() || address.isNotBlank() || birthday.isNotBlank()),
                onClick = { onConfirm(mapOf("name" to name.trim(), "phone" to phone.trim(), "email" to email.trim(), "address" to address.trim(), "birthday" to birthday.trim())) },
            ) { Text(stringResource(Res.string.sug_save)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}

/** A shared place to keep: the place and notes are editable, «Completa con ERI» fills them from OpenStreetMap (§362.6). */
@Composable
private fun PlaceDialog(
    card: SuggestionDto, busy: Boolean, error: String?, onEnrich: suspend (String) -> List<EnrichCandidate>,
    onCancel: () -> Unit, onConfirm: (Map<String, String>) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    val linkOpener = rememberLinkOpener()
    var place by remember(card.id) { mutableStateOf(card.fields["place"].orEmpty()) }
    var notes by remember(card.id) { mutableStateOf(card.fields["notes"].orEmpty()) }
    var looking by remember(card.id) { mutableStateOf(false) }
    var msg by remember(card.id) { mutableStateOf<org.jetbrains.compose.resources.StringResource?>(null) }
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        title = { Text(stringResource(Res.string.sug_confirm_place_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = place, onValueChange = { place = it.take(200) }, label = { Text(stringResource(Res.string.sched_field_place)) }, minLines = 1, maxLines = 3)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = { openInMaps(linkOpener, place) }, enabled = place.isNotBlank()) { Text(stringResource(Res.string.sug_open_maps)) }
                    OutlinedButton(
                        enabled = !busy && !looking && place.isNotBlank(),
                        onClick = {
                            looking = true; msg = null
                            scope.launch {
                                try {
                                    val found = onEnrich(place)
                                    if (found.isEmpty()) msg = Res.string.sched_enrich_none else found.first().let { place = it.place; notes = it.notes }
                                } catch (e: CancellationException) {
                                    throw e
                                } catch (e: Exception) {
                                    msg = Res.string.sched_enrich_failed
                                } finally {
                                    looking = false
                                }
                            }
                        },
                    ) { Text(stringResource(if (looking) Res.string.sched_enriching else Res.string.sched_enrich)) }
                }
                Text(msg?.let { stringResource(it) } ?: stringResource(Res.string.sched_enrich_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
                OutlinedTextField(value = notes, onValueChange = { notes = it.take(400) }, label = { Text(stringResource(Res.string.sched_field_notes)) }, minLines = 2, maxLines = 5)
                if (error != null) Text(error, style = BrainType.meta, color = BrainTheme.colors.rose)
            }
        },
        confirmButton = {
            TextButton(enabled = !busy && place.isNotBlank(), onClick = { onConfirm(mapOf("place" to place.trim(), "notes" to notes.trim())) }) { Text(stringResource(Res.string.sug_save)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}

/** Before and after of an event that already exists; the new day and time are editable, the length is kept. Nothing moves before «Sposta». */
@Composable
private fun MoveDialog(card: SuggestionDto, busy: Boolean, error: String?, onCancel: () -> Unit, onConfirm: (Map<String, String>) -> Unit) {
    val context = LocalContext.current
    val locale = LocalConfiguration.current.locales[0]
    val start0 = remember(card.id) { OffsetDateTime.parse(card.after["start"]) }
    val end0 = remember(card.id) { runCatching { OffsetDateTime.parse(card.after["end"]) }.getOrNull() }
    var slot by remember(card.id) { mutableStateOf(start0 to (end0 ?: start0.plusHours(1))) }
    val fmt = DateTimeFormatter.ofPattern("EEE d MMM HH:mm", locale)
    AlertDialog(
        onDismissRequest = { if (!busy) onCancel() },
        title = { Text(stringResource(Res.string.sug_confirm_move_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(card.fields["title"].orEmpty(), style = BrainType.body)
                Text(stringResource(Res.string.sug_move_before), style = BrainType.meta, color = BrainTheme.colors.t3)
                Text(runCatching { OffsetDateTime.parse(card.before["start"]).format(fmt) }.getOrDefault(card.before["start"].orEmpty()), style = BrainType.body)
                Text(stringResource(Res.string.sug_move_after), style = BrainType.meta, color = BrainTheme.colors.t3)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = {
                        val s = slot.first
                        DatePickerDialog(context, { _, y, m, d ->
                            val (a, b) = shiftSlot(slot.first, slot.second, LocalDate.of(y, m + 1, d), slot.first.hour, slot.first.minute); slot = a to b
                        }, s.year, s.monthValue - 1, s.dayOfMonth).show()
                    }) { Text(slot.first.format(DateTimeFormatter.ofPattern("EEE d MMM", locale))) }
                    OutlinedButton(onClick = {
                        val s = slot.first
                        TimePickerDialog(context, { _, h, min ->
                            val (a, b) = shiftSlot(slot.first, slot.second, slot.first.toLocalDate(), h, min); slot = a to b
                        }, s.hour, s.minute, true).show()
                    }) { Text(slot.first.format(DateTimeFormatter.ofPattern("HH:mm"))) }
                }
                if (error != null) Text(error, style = BrainType.meta, color = BrainTheme.colors.rose)
            }
        },
        confirmButton = {
            TextButton(enabled = !busy, onClick = { onConfirm(mapOf("start" to slot.first.toString(), "end" to slot.second.toString())) }) { Text(stringResource(Res.string.sug_move)) }
        },
        dismissButton = { TextButton(enabled = !busy, onClick = onCancel) { Text(stringResource(Res.string.sched_cancel)) } },
    )
}
