package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import io.github.enricof64.eri.tasks.ui.TasksDev
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Repeat
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Flag
import androidx.compose.material.icons.rounded.NotificationsActive
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Tag
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.input.ImeAction
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.ParsedQuickAdd
import org.jetbrains.compose.resources.pluralStringResource
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.rememberDatePickerState
import io.github.enricof64.eri.tasks.data.Reminder
import kotlinx.datetime.LocalTime
import kotlinx.datetime.atStartOfDayIn
import kotlinx.datetime.toLocalDateTime
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.core.sync.SyncStatus
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskStore
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.domain.TaskOps
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.launch
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.number
import kotlinx.datetime.plus
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource


/** The task editor: autosaves a moment after every change, and when it closes. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun TaskEditorScreen(env: TasksEnv, model: TasksModel, events: MutableSharedFlow<TasksEvent>, localId: String, onClose: () -> Unit) {
    val c = BrainTheme.colors
    val st by model.state.collectAsState()
    var task by remember(localId) { mutableStateOf<LocalTask?>(null) }
    var title by remember(localId) { mutableStateOf("") }
    var notes by remember(localId) { mutableStateOf("") }
    var priority by remember(localId) { mutableStateOf(0) }
    var due by remember(localId) { mutableStateOf<String?>(null) }
    var listId by remember(localId) { mutableStateOf("") }
    var rrule by remember(localId) { mutableStateOf<String?>(null) }
    var labels by remember(localId) { mutableStateOf<List<String>>(emptyList()) }
    var assignee by remember(localId) { mutableStateOf<String?>(null) }
    var reminders by remember(localId) { mutableStateOf<List<Reminder>>(emptyList()) }
    var labelDraft by remember(localId) { mutableStateOf("") }
    var picking by remember(localId) { mutableStateOf(false) }
    var isDone by remember(localId) { mutableStateOf(false) }
    var loaded by remember(localId) { mutableStateOf(false) }
    var confirmDelete by remember(localId) { mutableStateOf(false) }
    var subDraft by remember(localId) { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val zone = env.zone()
    val today = TaskBoard.today(kotlin.time.Instant.fromEpochMilliseconds(env.clock()), zone)

    LaunchedEffect(localId) {
        val t = model.task(localId)
        if (t == null) { onClose(); return@LaunchedEffect }
        task = t; title = t.fields.title; notes = t.fields.notes; priority = t.fields.priority; due = t.fields.due; listId = t.listId; isDone = t.fields.done
        rrule = t.fields.rrule; labels = t.fields.labels; reminders = t.fields.reminders; assignee = t.fields.assignedTo
        loaded = true
    }
    // What the person sees in the subtask list follows the store (sync and the add field both change it).
    val current = st.subtasks[task?.uid].orEmpty().sortedBy { it.fields.position ?: Long.MAX_VALUE }
    suspend fun save() {
        if (!loaded) return
        env.ops.edit(localId, listId = listId.takeIf { it.isNotEmpty() }) { f ->
            f.copy(title = title.trim().ifEmpty { f.title }, notes = notes, priority = priority, due = due, rrule = rrule, labels = labels, reminders = if (due == null) emptyList() else reminders, assignedTo = assignee)
        }
    }
    LaunchedEffect(title, notes, priority, due, listId, rrule, labels, reminders, assignee) {
        if (!loaded) return@LaunchedEffect
        delay(500)
        save()
    }
    val close: () -> Unit = { scope.launch { save(); onClose() } }

    Column(Modifier.fillMaxSize().statusBarsPadding().imePadding().navigationBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = close) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.close), tint = c.t1) }
            Text(stringResource(Res.string.editor_title), style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            IconButton(onClick = { confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.delete), tint = c.t2) }
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Field(stringResource(Res.string.field_title)) {
                BasicTextField(title, { title = it }, textStyle = BrainType.cardTitle.copy(fontSize = 18.sp, color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
            }
            Field(stringResource(Res.string.field_notes)) {
                Box(Modifier.fillMaxWidth().height(110.dp)) {
                    BasicTextField(notes, { notes = it }, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
                }
            }
            Label(stringResource(Res.string.field_due))
            val parsed = remember(due, zone) { Dues.parse(due, zone) }
            Text(parsed?.let { dueText(it, today) } ?: stringResource(Res.string.due_none), style = BrainType.body, color = c.t1)
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                item { BrainChip(stringResource(Res.string.due_none), parsed == null, { due = null }) }
                item { BrainChip(stringResource(Res.string.due_today), parsed?.date == today, { due = withDay(due, today, zone) }) }
                item { BrainChip(stringResource(Res.string.due_tomorrow), parsed?.date == today.plus(1, DateTimeUnit.DAY), { due = withDay(due, today.plus(1, DateTimeUnit.DAY), zone) }) }
                item { BrainChip(stringResource(Res.string.due_next_week), parsed?.date == today.plus(7, DateTimeUnit.DAY), { due = withDay(due, today.plus(7, DateTimeUnit.DAY), zone) }) }
                item { BrainChip("−1", false, { due = withDay(due, (parsed?.date ?: today).plus(-1, DateTimeUnit.DAY), zone) }) }
                item { BrainChip("+1", false, { due = withDay(due, (parsed?.date ?: today).plus(1, DateTimeUnit.DAY), zone) }) }
            }
            DueExtras(
                due = due, zone = zone, today = today, rrule = rrule, reminders = reminders, italian = isItalian(),
                onPick = { picking = true }, onDue = { due = it }, onRrule = { rrule = it }, onReminders = { reminders = it },
            )
            Label(stringResource(Res.string.field_priority))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                BrainChip(stringResource(Res.string.prio_none), priority == 0, { priority = 0 })
                BrainChip(stringResource(Res.string.prio_low), priority == 1, { priority = 1 }, dot = c.aqua)
                BrainChip(stringResource(Res.string.prio_medium), priority == 2, { priority = 2 }, dot = c.amber)
                BrainChip(stringResource(Res.string.prio_high), priority == 3, { priority = 3 }, dot = c.rose)
            }
            val writable = st.lists.filter { !it.readonly }
            if (writable.size > 1) {
                Label(stringResource(Res.string.field_list))
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    items(writable, key = { it.id }) { l -> BrainChip(l.name, listId == l.id, { listId = l.id }) }
                }
            }
            // on a shared list: who does it (the people of the list; «Nobody» clears it)
            val members = st.lists.firstOrNull { it.id == listId }?.takeIf { it.isShared }?.members?.filter { it.userId != null }.orEmpty()
            if (members.isNotEmpty()) {
                Label(stringResource(Res.string.field_assignee))
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    BrainChip(stringResource(Res.string.assignee_nobody), assignee == null, { assignee = null })
                    members.forEach { m -> BrainChip(m.displayName.ifBlank { m.initials }, assignee == m.userId, { assignee = m.userId }) }
                }
            }
            Label(stringResource(Res.string.field_labels))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                labels.forEach { l -> BrainChip("#$l  ×", true, { labels = labels - l }) }
            }
            Row(Modifier.fillMaxWidth().height(44.dp).clip(CircleShape).background(c.s2).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) {
                    if (labelDraft.isEmpty()) Text(stringResource(Res.string.label_hint), style = BrainType.body, color = c.t3)
                    BasicTextField(labelDraft, { labelDraft = it.take(40) }, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
                }
                IconButton(onClick = {
                    val l = labelDraft.trim().trimStart('#')
                    if (l.isNotEmpty() && labels.none { it.equals(l, true) }) labels = labels + l
                    labelDraft = ""
                }, enabled = labelDraft.isNotBlank()) { Icon(Icons.Rounded.Add, stringResource(Res.string.add_button), tint = c.t1) }
            }
            Label(stringResource(Res.string.field_subtasks))
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                current.forEach { s ->
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        RoundCheck(s.fields.done, onClick = { scope.launch { env.ops.setDone(s.localId, !s.fields.done) } }, size = 20.dp, urgent = s.fields.priority >= 3 && !s.fields.done)
                        Text(s.fields.title, style = BrainType.body, color = if (s.fields.done) c.t3 else c.t1, modifier = Modifier.weight(1f),
                            textDecoration = if (s.fields.done) TextDecoration.LineThrough else null)
                    }
                }
                Row(Modifier.fillMaxWidth().height(44.dp).clip(CircleShape).background(c.s2).padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Box(Modifier.weight(1f)) {
                        if (subDraft.isEmpty()) Text(stringResource(Res.string.subtask_hint), style = BrainType.body, color = c.t3)
                        BasicTextField(subDraft, { subDraft = it }, singleLine = true, textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth())
                    }
                    IconButton(onClick = {
                        val text = subDraft
                        val parent = task ?: return@IconButton
                        if (text.isBlank()) return@IconButton
                        subDraft = ""
                        scope.launch { env.ops.addTitle(text, parent.listId, parentUid = parent.uid) }
                    }, enabled = subDraft.isNotBlank()) { Icon(Icons.Rounded.Add, stringResource(Res.string.add_button), tint = c.t1) }
                }
            }
            Spacer(Modifier.height(4.dp))
            BrainButton(
                stringResource(if (isDone) Res.string.reopen_label else Res.string.done_label), onClick = { scope.launch { save(); env.ops.setDone(localId, !isDone); onClose() } },
                icon = Icons.Rounded.Check, height = 46.dp, filled = !isDone, modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(24.dp))
        }
    }
    if (picking) DuePickerDialog(due?.let { Dues.parse(it, zone)?.date } ?: today, onDismiss = { picking = false }) { d -> picking = false; due = withDay(due, d, zone) }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(Res.string.delete_title)) },
            text = { Text(stringResource(Res.string.delete_body)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; scope.launch { val snap = env.store.get(localId); env.ops.delete(localId); snap?.let { events.tryEmit(TasksEvent.Deleted(it)) }; onClose() } }) { Text(stringResource(Res.string.delete)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

/** The new due string for [day], keeping the time of day of [current] if it has one. */
private fun withDay(current: String?, day: LocalDate, zone: TimeZone): String =
    Dues.parse(current, zone)?.onDay(day)?.wire() ?: day.toString()

@Composable
private fun Label(text: String) {
    Text(text, style = BrainType.overline, color = BrainTheme.colors.t3)
}

@Composable
private fun Field(label: String, content: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Label(label)
        Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(14.dp)).padding(14.dp)) { content() }
    }
}


/** What goes with the due date: time of day, repeat and reminder (the same choices as the Android editor, as chips). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun DueExtras(
    due: String?, zone: TimeZone, today: LocalDate, rrule: String?, reminders: List<Reminder>, italian: Boolean,
    onPick: () -> Unit, onDue: (String?) -> Unit, onRrule: (String?) -> Unit, onReminders: (List<Reminder>) -> Unit,
) {
    val c = BrainTheme.colors
    val parsed = Dues.parse(due, zone)
    val hasTime = parsed?.time != null
    fun at(h: Int) = (parsed ?: DueValue(today, null, zone)).copy(time = LocalTime(h, 0)).wire()
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        BrainChip(stringResource(Res.string.due_pick), false, onPick, icon = Icons.Rounded.Event)
        BrainChip(stringResource(Res.string.time_none), parsed != null && !hasTime, { parsed?.let { onDue(it.copy(time = null).wire()) } })
        listOf(9, 12, 18).forEach { h -> BrainChip(hhmm(h, 0), parsed?.time?.let { it.hour == h && it.minute == 0 } == true, { onDue(at(h)) }) }
        // a time typed in the quick add («alle 15:30») is none of the three: shown selected so the row never looks empty
        parsed?.time?.takeIf { t -> t.minute != 0 || t.hour !in listOf(9, 12, 18) }?.let { t -> BrainChip(hhmm(t.hour, t.minute), true, {}) }
    }
    if (parsed == null) return
    Label(stringResource(Res.string.field_repeat))
    val rules = listOf(
        null to Res.string.repeat_none, "FREQ=DAILY" to Res.string.repeat_daily, "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR" to Res.string.repeat_weekdays,
        "FREQ=WEEKLY" to Res.string.repeat_weekly, "FREQ=MONTHLY" to Res.string.repeat_monthly, "FREQ=YEARLY" to Res.string.repeat_yearly,
    )
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        rules.forEach { (r, label) -> BrainChip(stringResource(label), rrule == r, { onRrule(r) }) }
    }
    // a rule typed in the quick add that is none of the above (every 2 weeks, every monday and thursday…) stays and is shown
    if (rrule != null && rules.none { it.first == rrule }) {
        Text(stringResource(Res.string.repeats, RecurrenceRules.describe(rrule, italian) ?: rrule), style = BrainType.meta, color = c.t3)
    }
    Label(stringResource(Res.string.field_reminder))
    if (!hasTime) {
        Text(stringResource(Res.string.reminder_needs_time), style = BrainType.meta, color = c.t3)
    } else {
        val options = listOf(null to Res.string.reminder_none, 0 to Res.string.reminder_at_due, 10 to Res.string.reminder_10, 60 to Res.string.reminder_60, 1440 to Res.string.reminder_1440)
        val current = reminders.firstOrNull()?.beforeMin
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (current != null && options.none { it.first == current }) {
                BrainChip(stringResource(Res.string.chip_reminder_short, current), true, {})
            }
            options.forEach { (min, label) ->
                BrainChip(stringResource(label), if (min == null) reminders.isEmpty() else current == min, { onReminders(if (min == null) emptyList() else listOf(Reminder(beforeMin = min))) })
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DuePickerDialog(initial: LocalDate, onDismiss: () -> Unit, onPick: (LocalDate) -> Unit) {
    val state = rememberDatePickerState(initialSelectedDateMillis = initial.atStartOfDayIn(TimeZone.UTC).toEpochMilliseconds())
    DatePickerDialog(
        onDismissRequest = onDismiss,
        confirmButton = {
            TextButton(onClick = {
                state.selectedDateMillis?.let { onPick(kotlin.time.Instant.fromEpochMilliseconds(it).toLocalDateTime(TimeZone.UTC).date) } ?: onDismiss()
            }) { Text(stringResource(Res.string.ok)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    ) { DatePicker(state) }
}
