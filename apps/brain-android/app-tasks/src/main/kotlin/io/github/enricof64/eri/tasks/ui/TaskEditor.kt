// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import android.Manifest
import android.content.Intent
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import io.github.enricof64.eri.tasks.screens.PermissionHint
import io.github.enricof64.eri.tasks.screens.TaskEditorContent
import io.github.enricof64.eri.tasks.screens.dueText
import io.github.enricof64.eri.tasks.screens.systemToday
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
import androidx.core.net.toUri
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.tasks.BuildConfig
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.eri.AskEri
import io.github.enricof64.eri.tasks.reminders.ReminderScheduler
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import kotlinx.datetime.TimeZone

/**
 * The editor of one task on Android: follows the store, and plugs the phone into [TaskEditorContent]: the notification and
 * exact-alarm permissions of reminders, and «Ask ERI» (a draft in ERI Chat).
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
    val notifPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    fun ensureReminderPermissions() {
        if (Build.VERSION.SDK_INT >= 33 && !ReminderScheduler.notificationsAllowed(ctx)) {
            notifPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
    TaskEditorContent(
        task = t, subs = subs, lists = ui.lists, me = ui.me, onClose = onClose, projects = ui.projects,
        onEdit = { listId, change -> vm.edit(localId, listId, change) },
        onToggle = vm::toggleDone, onDelete = { vm.delete(it) },
        onAddSub = { s -> scope.launch { vm.actions.add(TaskFields(title = s, parentUid = t.uid), t.listId) } },
        onReminderAdded = ::ensureReminderPermissions,
        reminderHints = {
            if (!ReminderScheduler.notificationsAllowed(ctx)) {
                PermissionHint(stringResource(R.string.reminder_notif_off)) { ensureReminderPermissions() }
            } else if (!ReminderScheduler.canExact(ctx)) {
                PermissionHint(stringResource(R.string.reminder_exact_off)) { ctx.startActivity(ReminderScheduler.exactSettingsIntent(ctx)) }
            }
        },
        askEri = { AskEriSection(app, t, assistantName) },
    )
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
    val due = Dues.parse(t.fields.due, TimeZone.currentSystemDefault())
    val suffix = due?.let { stringResource(R.string.ask_due_suffix, dueText(it, systemToday())) }.orEmpty()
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
