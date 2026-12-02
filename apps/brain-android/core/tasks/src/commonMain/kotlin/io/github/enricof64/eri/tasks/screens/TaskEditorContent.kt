// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.ProjectChoice
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.atStartOfDayIn
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay

/**
 * One task: title, done, list, due (date + time), repeat, priority, labels, reminders, notes, subtasks, delete. Every change
 * is saved at once (text after a short pause). The platform sits in the slots: [reminderHints] (notification and exact-alarm
 * permission lines, shown when the task has reminders), [onReminderAdded] (ask for the permission) and [askEri] (the «Ask ERI» section).
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun TaskEditorContent(
    task: LocalTask,
    subs: List<LocalTask>,
    lists: List<LocalList>,
    me: String?,
    onClose: () -> Unit,
    onEdit: (listId: String?, change: (TaskFields) -> TaskFields) -> Unit,
    onToggle: (LocalTask) -> Unit,
    onDelete: (LocalTask) -> Unit,
    onAddSub: (String) -> Unit,
    /** The projects this task can be assigned to (cached, so also offline); empty = no project field unless the task has one. */
    projects: List<ProjectChoice> = emptyList(),
    onReminderAdded: () -> Unit = {},
    reminderHints: @Composable () -> Unit = {},
    askEri: @Composable () -> Unit = {},
) {
    val t = task
    val localId = t.localId
    val f = t.fields
    val list = lists.firstOrNull { it.id == t.listId }
    val readonly = list?.readonly == true
    val zone = TimeZone.currentSystemDefault()
    val today = systemToday()
    fun edit(listId: String? = null, change: (TaskFields) -> TaskFields) = onEdit(listId, change)

    var title by remember(localId) { mutableStateOf(f.title) }
    var notes by remember(localId) { mutableStateOf(f.notes) }
    LaunchedEffect(title) { delay(600); if (title.isNotBlank() && title != t.fields.title) edit { it.copy(title = title.trim()) } }
    LaunchedEffect(notes) { delay(600); if (notes != t.fields.notes) edit { it.copy(notes = notes) } }

    var pickDate by remember { mutableStateOf(false) }
    var pickTime by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var listMenu by remember { mutableStateOf(false) }
    var projectMenu by remember { mutableStateOf(false) }
    var repeatMenu by remember { mutableStateOf(false) }
    var reminderMenu by remember { mutableStateOf(false) }
    var newLabel by remember { mutableStateOf("") }
    var newSub by remember { mutableStateOf("") }
    val due = Dues.parse(f.due, zone)

    Scaffold(
        topBar = {
            TopAppBar(
                title = {},
                navigationIcon = { IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back)) } },
                actions = {
                    if (!readonly) IconButton(onClick = { confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.delete)) }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            )
        },
        containerColor = MaterialTheme.colorScheme.background,
    ) { pad ->
        Column(
            Modifier.padding(pad).fillMaxSize().imePadding().verticalScroll(rememberScrollState()).padding(horizontal = Space.lg),
            verticalArrangement = Arrangement.spacedBy(Space.md),
        ) {
            if (readonly) Text(stringResource(Res.string.read_only_list), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = f.done, onCheckedChange = { onToggle(t) }, enabled = !readonly)
                OutlinedTextField(value = title, onValueChange = { title = it }, enabled = !readonly,
                    placeholder = { Text(stringResource(Res.string.title_hint)) }, textStyle = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f))
            }

            // list
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.list) + ": ", style = MaterialTheme.typography.labelLarge)
                TextButton(onClick = { listMenu = true }, enabled = !readonly) { Text(list?.name ?: "—") }
                DropdownMenu(expanded = listMenu, onDismissRequest = { listMenu = false }) {
                    lists.filter { !it.readonly }.forEach { l ->
                        DropdownMenuItem(text = { Text(l.name + if (l.shared && l.owner != null) " · ${l.owner}" else "") },
                            onClick = { listMenu = false; edit(listId = l.id) { if (l.isShared) it.copy(projectId = null) else it.copy(assignedTo = null) } })
                    }
                }
            }

            // project: an attribute of THIS task (the task stays in its list and personal); not for a task of a shared list
            if (projects.isNotEmpty() || f.projectId != null) {
                val sharedList = list?.isShared == true
                val current = projects.firstOrNull { it.id == f.projectId }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(Res.string.project_field) + ": ", style = MaterialTheme.typography.labelLarge)
                    TextButton(onClick = { projectMenu = true }, enabled = !readonly && !sharedList) {
                        Text(current?.label ?: if (f.projectId != null) stringResource(Res.string.project_unknown) else stringResource(Res.string.project_none))
                    }
                    DropdownMenu(expanded = projectMenu, onDismissRequest = { projectMenu = false }) {
                        DropdownMenuItem(text = { Text(stringResource(Res.string.project_none)) },
                            onClick = { projectMenu = false; edit { it.copy(projectId = null) } })
                        projects.forEach { p ->
                            DropdownMenuItem(text = { Text(p.label) }, onClick = { projectMenu = false; edit { it.copy(projectId = p.id) } })
                        }
                    }
                }
                Text(stringResource(if (sharedList) Res.string.project_shared_hint else Res.string.project_only_you),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }

            // shared list (§36.9): who it is for, who added / completed it
            if (list != null && list.isShared) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    MemberAvatars(list.members, me)
                    attributionLine(t, list, me)?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                AssigneePicker(list, me, f.assignedTo, enabled = !readonly) { who -> edit { it.copy(assignedTo = who) } }
            }

            // due
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.due) + ": ", style = MaterialTheme.typography.labelLarge)
                AssistChip(onClick = { pickDate = true }, enabled = !readonly,
                    label = { Text(due?.let { dueText(DueValue(it.date), today) } ?: stringResource(Res.string.no_due)) })
                if (due != null) {
                    AssistChip(onClick = { pickTime = true }, enabled = !readonly,
                        label = { Text(due.time?.let { timeText(it) } ?: stringResource(Res.string.add_time)) })
                    IconButton(onClick = { edit { it.copy(due = null, reminders = it.reminders.filter { r -> r.at != null }) } }, enabled = !readonly) {
                        Icon(Icons.Rounded.Close, stringResource(Res.string.clear))
                    }
                }
            }

            // repeat
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.repeat) + ": ", style = MaterialTheme.typography.labelLarge)
                TextButton(onClick = { repeatMenu = true }, enabled = !readonly) {
                    Text(RecurrenceRules.describe(f.rrule, isItalian()) ?: stringResource(Res.string.repeat_none))
                }
                DropdownMenu(expanded = repeatMenu, onDismissRequest = { repeatMenu = false }) {
                    listOf(null to Res.string.repeat_none, "FREQ=DAILY" to Res.string.repeat_daily,
                        "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR" to Res.string.repeat_weekdays, "FREQ=WEEKLY" to Res.string.repeat_weekly,
                        "FREQ=MONTHLY" to Res.string.repeat_monthly, "FREQ=YEARLY" to Res.string.repeat_yearly).forEach { (rule, label) ->
                        DropdownMenuItem(text = { Text(stringResource(label)) }, onClick = {
                            repeatMenu = false
                            edit { cur -> cur.copy(rrule = rule, due = cur.due ?: if (rule != null) today.toString() else null) }
                        })
                    }
                }
            }

            // priority
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(stringResource(Res.string.priority) + ": ", style = MaterialTheme.typography.labelLarge)
                listOf(Res.string.priority_none, Res.string.priority_low, Res.string.priority_medium, Res.string.priority_high).forEachIndexed { i, s ->
                    FilterChip(selected = f.priority == i, onClick = { edit { it.copy(priority = i) } }, enabled = !readonly,
                        label = { Text(stringResource(s)) })
                }
            }

            // reminders
            Text(stringResource(Res.string.reminders), style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                f.reminders.forEachIndexed { i, r ->
                    InputChip(selected = false, onClick = {}, label = { Text(reminderLabel(r, zone, today)) },
                        trailingIcon = {
                            IconButton(onClick = { edit { it.copy(reminders = it.reminders.filterIndexed { j, _ -> j != i }) } }) {
                                Icon(Icons.Rounded.Close, stringResource(Res.string.clear))
                            }
                        })
                }
                Column {
                    AssistChip(onClick = { reminderMenu = true }, enabled = !readonly, leadingIcon = { Icon(Icons.Rounded.Add, null) },
                        label = { Text(stringResource(Res.string.reminder_add)) })
                    DropdownMenu(expanded = reminderMenu, onDismissRequest = { reminderMenu = false }) {
                        if (due == null) DropdownMenuItem(text = { Text(stringResource(Res.string.reminder_needs_due)) }, onClick = { reminderMenu = false })
                        else listOf(0, 10, 30, 60, 1440).forEach { m ->
                            DropdownMenuItem(text = { Text(reminderLabel(Reminder(beforeMin = m), zone, today)) }, onClick = {
                                reminderMenu = false
                                onReminderAdded()
                                edit { cur -> cur.copy(reminders = (cur.reminders + Reminder(beforeMin = m)).distinct()) }
                            })
                        }
                    }
                }
            }
            if (f.reminders.isNotEmpty()) reminderHints()

            // labels
            Text(stringResource(Res.string.labels), style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                f.labels.forEach { l ->
                    InputChip(selected = false, onClick = {}, label = { Text("#$l") }, trailingIcon = {
                        IconButton(onClick = { edit { it.copy(labels = it.labels - l) } }) { Icon(Icons.Rounded.Close, stringResource(Res.string.clear)) }
                    })
                }
            }
            if (!readonly) OutlinedTextField(value = newLabel, onValueChange = { newLabel = it.replace(",", "") }, singleLine = true,
                placeholder = { Text(stringResource(Res.string.label_add)) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    val l = newLabel.trim().trimStart('#', '@')
                    if (l.isNotEmpty()) edit { it.copy(labels = (it.labels + l).distinctBy { x -> x.lowercase() }) }
                    newLabel = ""
                }), modifier = Modifier.fillMaxWidth())

            // notes
            OutlinedTextField(value = notes, onValueChange = { notes = it }, enabled = !readonly,
                placeholder = { Text(stringResource(Res.string.notes_hint)) }, minLines = 3, modifier = Modifier.fillMaxWidth())

            // subtasks
            HorizontalDivider()
            Text(stringResource(Res.string.subtasks), style = MaterialTheme.typography.labelLarge)
            subs.forEach { s ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = s.fields.done, onCheckedChange = { onToggle(s) }, enabled = !readonly)
                    Text(s.fields.title, modifier = Modifier.weight(1f))
                }
            }
            if (!readonly) OutlinedTextField(value = newSub, onValueChange = { newSub = it }, singleLine = true,
                placeholder = { Text(stringResource(Res.string.subtask_add)) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    val s = newSub.trim()
                    if (s.isNotEmpty()) onAddSub(s)
                    newSub = ""
                }), modifier = Modifier.fillMaxWidth())

            // ask ERI
            HorizontalDivider()
            askEri()
            Row(Modifier.padding(bottom = Space.xl)) {}
        }
    }

    if (pickDate) {
        val init = (due?.date ?: today).atStartOfDayIn(TimeZone.UTC).toEpochMilliseconds()
        val st = rememberDatePickerState(initialSelectedDateMillis = init)
        DatePickerDialog(
            onDismissRequest = { pickDate = false },
            confirmButton = {
                TextButton(onClick = {
                    pickDate = false
                    st.selectedDateMillis?.let { ms ->
                        val d = Instant.fromEpochMilliseconds(ms).toLocalDateTime(TimeZone.UTC).date
                        edit { cur ->
                            val old = Dues.parse(cur.due, zone)
                            cur.copy(due = (if (old?.time != null) DueValue(d, old.time, zone) else DueValue(d)).wire())
                        }
                    }
                }) { Text(stringResource(Res.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { pickDate = false }) { Text(stringResource(Res.string.cancel)) } },
        ) { DatePicker(state = st) }
    }
    if (pickTime && due != null) {
        val cur = due.time ?: LocalTime(9, 0)
        val st = rememberTimePickerState(initialHour = cur.hour, initialMinute = cur.minute, is24Hour = true)
        AlertDialog(
            onDismissRequest = { pickTime = false },
            confirmButton = {
                TextButton(onClick = {
                    pickTime = false
                    edit { c ->
                        val d = Dues.parse(c.due, zone)?.date ?: today
                        c.copy(due = DueValue(d, LocalTime(st.hour, st.minute), zone).wire())
                    }
                }) { Text(stringResource(Res.string.ok)) }
            },
            dismissButton = {
                Row {
                    if (due.time != null) TextButton(onClick = { pickTime = false; edit { c -> c.copy(due = DueValue(due.date).wire()) } }) {
                        Text(stringResource(Res.string.clear))
                    }
                    TextButton(onClick = { pickTime = false }) { Text(stringResource(Res.string.cancel)) }
                }
            },
            text = { TimePicker(state = st) },
        )
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            text = { Text(stringResource(Res.string.delete_task_text, f.title)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; onDelete(t); onClose() }) { Text(stringResource(Res.string.delete)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

@Composable
fun PermissionHint(text: String, onAllow: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.weight(1f))
        TextButton(onClick = onAllow) { Text(stringResource(Res.string.allow)) }
    }
}

@Composable
private fun reminderLabel(r: Reminder, zone: TimeZone, today: LocalDate): String = when {
    r.at != null -> Dues.parse(r.at, zone)?.let { dueText(it, today) } ?: r.at!!
    r.beforeMin == 0 -> stringResource(Res.string.reminder_at_due)
    r.beforeMin != null -> {
        val m = r.beforeMin!!
        val span = when {
            m % 1440 == 0 -> "${m / 1440} d"
            m % 60 == 0 -> "${m / 60} h"
            else -> "$m min"
        }
        stringResource(Res.string.reminder_before, span)
    }
    else -> ""
}


/** «09:00»; a due with seconds shows them, as Android's `LocalTime.toString`. */
private fun timeText(t: LocalTime): String = hhmm(t.hour, t.minute) + if (t.second != 0) ":" + (if (t.second < 10) "0" else "") + t.second else ""
