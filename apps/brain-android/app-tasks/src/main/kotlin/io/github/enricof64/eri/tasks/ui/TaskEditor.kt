package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.MemberAvatars
import io.github.enricof64.eri.tasks.screens.attributionLine
import io.github.enricof64.eri.tasks.screens.AssigneePicker
import android.Manifest
import android.content.Intent
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.material.icons.rounded.AutoAwesome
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
import androidx.compose.material3.OutlinedButton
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.tasks.BuildConfig
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.domain.RecurrenceRules
import io.github.enricof64.eri.tasks.eri.AskEri
import io.github.enricof64.eri.tasks.reminders.ReminderScheduler
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.util.Locale

/**
 * One task: title, done, list, due (date + time), repeat, priority, labels,
 * reminders (with the notification and exact-alarm permission flow), notes,
 * subtasks, «Chiedi a ERI», delete. Every change is saved at once (text after
 * a short pause) and synced in the background.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun TaskEditor(
    app: TasksContainer,
    vm: TasksViewModel,
    localId: String,
    assistantName: String,
    online: Boolean,
    onClose: () -> Unit,
) {
    val ui by vm.ui.collectAsStateWithLifecycle()
    var task by remember(localId) { mutableStateOf<LocalTask?>(null) }
    var subs by remember(localId) { mutableStateOf<List<LocalTask>>(emptyList()) }
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val zone = ZoneId.systemDefault()
    // follow the store (sync, notification buttons): rows recompute on every change
    LaunchedEffect(localId, ui.rows, ui.counts) {
        task = vm.task(localId)
        subs = task?.let { vm.subtasks(it.uid) }.orEmpty()
    }
    val t = task
    if (t == null || t.deleted) {
        LaunchedEffect(t) { if (t?.deleted == true) onClose() }
        return
    }
    val f = t.fields
    val list = ui.lists.firstOrNull { it.id == t.listId }
    val readonly = list?.readonly == true
    fun edit(listId: String? = null, change: (TaskFields) -> TaskFields) = vm.edit(localId, listId, change)

    var title by remember(localId) { mutableStateOf(f.title) }
    var notes by remember(localId) { mutableStateOf(f.notes) }
    LaunchedEffect(title) { delay(600); if (title.isNotBlank() && title != t.fields.title) edit { it.copy(title = title.trim()) } }
    LaunchedEffect(notes) { delay(600); if (notes != t.fields.notes) edit { it.copy(notes = notes) } }

    var pickDate by remember { mutableStateOf(false) }
    var pickTime by remember { mutableStateOf(false) }
    var confirmDelete by remember { mutableStateOf(false) }
    var listMenu by remember { mutableStateOf(false) }
    var repeatMenu by remember { mutableStateOf(false) }
    var reminderMenu by remember { mutableStateOf(false) }
    var newLabel by remember { mutableStateOf("") }
    var newSub by remember { mutableStateOf("") }
    val due = Due.parse(f.due, zone)

    val notifPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    fun ensureReminderPermissions() {
        if (Build.VERSION.SDK_INT >= 33 && !ReminderScheduler.notificationsAllowed(ctx)) {
            notifPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = {},
                navigationIcon = { IconButton(onClick = onClose) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back)) } },
                actions = {
                    if (!readonly) IconButton(onClick = { confirmDelete = true }) { Icon(Icons.Rounded.Delete, stringResource(R.string.delete)) }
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
            if (readonly) Text(stringResource(R.string.read_only_list), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = f.done, onCheckedChange = { vm.toggleDone(t) }, enabled = !readonly)
                OutlinedTextField(value = title, onValueChange = { title = it }, enabled = !readonly,
                    placeholder = { Text(stringResource(R.string.title_hint)) }, textStyle = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f))
            }

            // list
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.list) + ": ", style = MaterialTheme.typography.labelLarge)
                TextButton(onClick = { listMenu = true }, enabled = !readonly) { Text(list?.name ?: "—") }
                DropdownMenu(expanded = listMenu, onDismissRequest = { listMenu = false }) {
                    ui.lists.filter { !it.readonly }.forEach { l ->
                        DropdownMenuItem(text = { Text(l.name + if (l.shared && l.owner != null) " · ${l.owner}" else "") },
                            onClick = { listMenu = false; edit(listId = l.id) { if (l.isShared) it else it.copy(assignedTo = null) } })
                    }
                }
            }

            // shared list (§36.9): who it is for, who added / completed it
            if (list != null && list.isShared) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    MemberAvatars(list.members, ui.me)
                    attributionLine(t, list, ui.me)?.let {
                        Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                AssigneePicker(list, ui.me, f.assignedTo, enabled = !readonly) { who -> edit { it.copy(assignedTo = who) } }
            }

            // due
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(R.string.due) + ": ", style = MaterialTheme.typography.labelLarge)
                AssistChip(onClick = { pickDate = true }, enabled = !readonly,
                    label = { Text(due?.let { dueLabel(Due.Day(it.date)) } ?: stringResource(R.string.no_due)) })
                if (due != null) {
                    AssistChip(onClick = { pickTime = true }, enabled = !readonly,
                        label = { Text((due as? Due.At)?.at?.toLocalTime()?.toString() ?: stringResource(R.string.add_time)) })
                    IconButton(onClick = { edit { it.copy(due = null, reminders = it.reminders.filter { r -> r.at != null }) } }, enabled = !readonly) {
                        Icon(Icons.Rounded.Close, stringResource(R.string.clear))
                    }
                }
            }

            // repeat
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(R.string.repeat) + ": ", style = MaterialTheme.typography.labelLarge)
                TextButton(onClick = { repeatMenu = true }, enabled = !readonly) {
                    Text(RecurrenceRules.describe(f.rrule, Locale.getDefault().language == "it") ?: stringResource(R.string.repeat_none))
                }
                DropdownMenu(expanded = repeatMenu, onDismissRequest = { repeatMenu = false }) {
                    listOf(null to R.string.repeat_none, "FREQ=DAILY" to R.string.repeat_daily,
                        "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR" to R.string.repeat_weekdays, "FREQ=WEEKLY" to R.string.repeat_weekly,
                        "FREQ=MONTHLY" to R.string.repeat_monthly, "FREQ=YEARLY" to R.string.repeat_yearly).forEach { (rule, label) ->
                        DropdownMenuItem(text = { Text(stringResource(label)) }, onClick = {
                            repeatMenu = false
                            edit { cur -> cur.copy(rrule = rule, due = cur.due ?: if (rule != null) LocalDate.now().toString() else null) }
                        })
                    }
                }
            }

            // priority
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(stringResource(R.string.priority) + ": ", style = MaterialTheme.typography.labelLarge)
                listOf(R.string.priority_none, R.string.priority_low, R.string.priority_medium, R.string.priority_high).forEachIndexed { i, s ->
                    FilterChip(selected = f.priority == i, onClick = { edit { it.copy(priority = i) } }, enabled = !readonly,
                        label = { Text(stringResource(s)) })
                }
            }

            // reminders
            Text(stringResource(R.string.reminders), style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                f.reminders.forEachIndexed { i, r ->
                    InputChip(selected = false, onClick = {}, label = { Text(reminderLabel(r, zone)) },
                        trailingIcon = {
                            IconButton(onClick = { edit { it.copy(reminders = it.reminders.filterIndexed { j, _ -> j != i }) } }) {
                                Icon(Icons.Rounded.Close, stringResource(R.string.clear))
                            }
                        })
                }
                Column {
                    AssistChip(onClick = { reminderMenu = true }, enabled = !readonly, leadingIcon = { Icon(Icons.Rounded.Add, null) },
                        label = { Text(stringResource(R.string.reminder_add)) })
                    DropdownMenu(expanded = reminderMenu, onDismissRequest = { reminderMenu = false }) {
                        if (due == null) DropdownMenuItem(text = { Text(stringResource(R.string.reminder_needs_due)) }, onClick = { reminderMenu = false })
                        else listOf(0, 10, 30, 60, 1440).forEach { m ->
                            DropdownMenuItem(text = { Text(reminderLabel(Reminder(beforeMin = m), zone)) }, onClick = {
                                reminderMenu = false
                                ensureReminderPermissions()
                                edit { cur -> cur.copy(reminders = (cur.reminders + Reminder(beforeMin = m)).distinct()) }
                            })
                        }
                    }
                }
            }
            if (f.reminders.isNotEmpty() && !ReminderScheduler.notificationsAllowed(ctx)) {
                PermissionHint(stringResource(R.string.reminder_notif_off)) { ensureReminderPermissions() }
            } else if (f.reminders.isNotEmpty() && !ReminderScheduler.canExact(ctx)) {
                PermissionHint(stringResource(R.string.reminder_exact_off)) { ctx.startActivity(ReminderScheduler.exactSettingsIntent(ctx)) }
            }

            // labels
            Text(stringResource(R.string.labels), style = MaterialTheme.typography.labelLarge)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                f.labels.forEach { l ->
                    InputChip(selected = false, onClick = {}, label = { Text("#$l") }, trailingIcon = {
                        IconButton(onClick = { edit { it.copy(labels = it.labels - l) } }) { Icon(Icons.Rounded.Close, stringResource(R.string.clear)) }
                    })
                }
            }
            if (!readonly) OutlinedTextField(value = newLabel, onValueChange = { newLabel = it.replace(",", "") }, singleLine = true,
                placeholder = { Text(stringResource(R.string.label_add)) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    val l = newLabel.trim().trimStart('#', '@')
                    if (l.isNotEmpty()) edit { it.copy(labels = (it.labels + l).distinctBy { x -> x.lowercase() }) }
                    newLabel = ""
                }), modifier = Modifier.fillMaxWidth())

            // notes
            OutlinedTextField(value = notes, onValueChange = { notes = it }, enabled = !readonly,
                placeholder = { Text(stringResource(R.string.notes_hint)) }, minLines = 3, modifier = Modifier.fillMaxWidth())

            // subtasks
            HorizontalDivider()
            Text(stringResource(R.string.subtasks), style = MaterialTheme.typography.labelLarge)
            subs.forEach { s ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Checkbox(checked = s.fields.done, onCheckedChange = { vm.toggleDone(s) }, enabled = !readonly)
                    Text(s.fields.title, modifier = Modifier.weight(1f))
                }
            }
            if (!readonly) OutlinedTextField(value = newSub, onValueChange = { newSub = it }, singleLine = true,
                placeholder = { Text(stringResource(R.string.subtask_add)) },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    val s = newSub.trim()
                    if (s.isNotEmpty()) scope.launch { vm.actions.add(TaskFields(title = s, parentUid = t.uid), t.listId) }
                    newSub = ""
                }), modifier = Modifier.fillMaxWidth())

            // ask ERI
            HorizontalDivider()
            AskEriSection(app, t, assistantName)
            Row(Modifier.padding(bottom = Space.xl)) {}
        }
    }

    if (pickDate) {
        val init = (due?.date ?: LocalDate.now()).atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
        val st = rememberDatePickerState(initialSelectedDateMillis = init)
        DatePickerDialog(
            onDismissRequest = { pickDate = false },
            confirmButton = {
                TextButton(onClick = {
                    pickDate = false
                    st.selectedDateMillis?.let { ms ->
                        val d = Instant.ofEpochMilli(ms).atZone(ZoneOffset.UTC).toLocalDate()
                        edit { cur ->
                            val old = Due.parse(cur.due, zone)
                            cur.copy(due = (if (old is Due.At) Due.At(d.atTime(old.at.toLocalTime()).atZone(zone)) else Due.Day(d)).wire())
                        }
                    }
                }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { pickDate = false }) { Text(stringResource(R.string.cancel)) } },
        ) { DatePicker(state = st) }
    }
    if (pickTime && due != null) {
        val cur = (due as? Due.At)?.at?.toLocalTime() ?: LocalTime.of(9, 0)
        val st = rememberTimePickerState(initialHour = cur.hour, initialMinute = cur.minute, is24Hour = true)
        AlertDialog(
            onDismissRequest = { pickTime = false },
            confirmButton = {
                TextButton(onClick = {
                    pickTime = false
                    edit { c ->
                        val d = Due.parse(c.due, zone)?.date ?: LocalDate.now()
                        c.copy(due = Due.At(d.atTime(st.hour, st.minute).atZone(zone)).wire())
                    }
                }) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = {
                Row {
                    if (due is Due.At) TextButton(onClick = { pickTime = false; edit { c -> c.copy(due = Due.Day(due.date).wire()) } }) {
                        Text(stringResource(R.string.clear))
                    }
                    TextButton(onClick = { pickTime = false }) { Text(stringResource(R.string.cancel)) }
                }
            },
            text = { TimePicker(state = st) },
        )
    }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            text = { Text(stringResource(R.string.delete_task_text, f.title)) },
            confirmButton = { TextButton(onClick = { confirmDelete = false; vm.delete(t); onClose() }) { Text(stringResource(R.string.delete)) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

@Composable
private fun PermissionHint(text: String, onAllow: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error, modifier = Modifier.weight(1f))
        TextButton(onClick = onAllow) { Text(stringResource(R.string.allow)) }
    }
}

@Composable
private fun reminderLabel(r: Reminder, zone: ZoneId): String = when {
    r.at != null -> Due.parse(r.at, zone)?.let { dueLabel(it) } ?: r.at!!
    r.beforeMin == 0 -> stringResource(R.string.reminder_at_due)
    r.beforeMin != null -> {
        val m = r.beforeMin!!
        val span = when {
            m % 1440 == 0 -> "${m / 1440} d"
            m % 60 == 0 -> "${m / 60} h"
            else -> "$m min"
        }
        stringResource(R.string.reminder_before, span)
    }
    else -> ""
}

/** «Chiedi a ERI»: plan it / break into subtasks / schedule it — a draft in ERI Chat, never sent for the person. */
@Composable
private fun AskEriSection(app: TasksContainer, t: LocalTask, assistantName: String) {
    val ctx = LocalContext.current
    var missing by remember { mutableStateOf(false) }
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val needsSync = stringResource(R.string.ask_needs_sync)
    Text(stringResource(R.string.ask_eri, assistantName), style = MaterialTheme.typography.labelLarge)
    val ref = t.ref
    val due = Due.parse(t.fields.due, ZoneId.systemDefault())
    val suffix = due?.let { stringResource(R.string.ask_due_suffix, dueLabel(it)) }.orEmpty()
    val drafts = listOf(
        R.string.ask_plan to stringResource(R.string.ask_plan_text, ref ?: "", t.fields.title, suffix),
        R.string.ask_breakdown to stringResource(R.string.ask_breakdown_text, ref ?: "", t.fields.title, suffix),
        R.string.ask_schedule to stringResource(R.string.ask_schedule_text, ref ?: "", t.fields.title, suffix),
    )
    FlowRowCompat {
        drafts.forEach { (label, draft) ->
            OutlinedButton(onClick = {
                if (ref == null) android.widget.Toast.makeText(ctx, needsSync, android.widget.Toast.LENGTH_LONG).show()
                else if (!AskEri.open(ctx, BuildConfig.CHAT_PACKAGE, draft)) missing = true
            }) {
                Icon(Icons.Rounded.AutoAwesome, null)
                Text(" " + stringResource(label))
            }
        }
    }
    if (missing) {
        val server = profiles.active?.serverUrl.orEmpty()
        AlertDialog(
            onDismissRequest = { missing = false },
            title = { Text(stringResource(R.string.chat_missing_title, BuildConfig.CHAT_APP_NAME)) },
            text = { Text(stringResource(R.string.chat_missing_text, AskEri.downloadPage(server))) },
            confirmButton = {
                TextButton(onClick = {
                    missing = false
                    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, AskEri.downloadPage(server).toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }) { Text(stringResource(R.string.open_download)) }
            },
            dismissButton = { TextButton(onClick = { missing = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun FlowRowCompat(content: @Composable () -> Unit) =
    FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.xs)) { content() }
