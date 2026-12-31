// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.List
import androidx.compose.material.icons.rounded.Alarm
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.People
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.Work
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.data.TasksApi
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.Shares
import io.github.enricof64.eri.tasks.data.TasksStatus
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

/** Sync, lists (show/hide, new, rename, share), reminder permissions, account. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TaskSettingsContent(
    profileKey: Any,
    api: suspend () -> TasksApi?,
    /** Reads the sync state again / syncs now, whatever the sync is. */
    refresh: suspend () -> Unit,
    syncNow: suspend () -> Unit,
    status: SyncStatus,
    online: Boolean,
    lists: List<LocalList>,
    hidden: Set<String>,
    me: String?,
    /** ERI Task's own push is on: a shared list's notifications arrive here and not in ERI Brain. */
    pushEnabled: Boolean,
    onSetHidden: (listId: String, hidden: Boolean) -> Unit,
    onBack: () -> Unit,
    /** «5 minutes ago» for the last sync (the phone's formatter). */
    relativeAgo: (Long) -> String,
    /** The pickers and sections of the phone: colour theme, notifications, the person's channels, reminder permissions, account. */
    themePicker: @Composable () -> Unit = {},
    notifications: @Composable () -> Unit = {},
    notifyChannels: @Composable () -> Unit = {},
    reminders: @Composable () -> Unit = {},
    account: @Composable () -> Unit = {},
) {
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf<TasksStatus?>(null) }
    var sharing by remember { mutableStateOf<LocalList?>(null) }
    var naming by remember { mutableStateOf<LocalList?>(null) }
    var creating by remember { mutableStateOf(false) }
    var creatingShared by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(profileKey, online) {
        refresh()
        if (online) server = runCatching { api()?.status() }.getOrNull()
    }
    // SPEC §79: «Lavoro: assegnati a me» (opt-in; null = an older server without the list)
    var work by remember { mutableStateOf<io.github.enricof64.eri.tasks.data.WorkTasks?>(null) }
    LaunchedEffect(profileKey, online) { if (online) work = runCatching { api()?.work() }.getOrNull() }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(Res.string.settings)) },
                navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back)) } },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            )
        },
        containerColor = MaterialTheme.colorScheme.background,
    ) { pad ->
        Column(
            Modifier.fillMaxSize().padding(pad).verticalScroll(rememberScrollState()).padding(Space.lg),
            verticalArrangement = Arrangement.spacedBy(Space.lg),
        ) {
            SectionCard(title = stringResource(Res.string.sync), icon = Icons.Rounded.Sync, accent = BrainTheme.colors.aqua) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    val last = status.lastSyncAt
                    Text(if (last != null) stringResource(Res.string.last_sync,
                        relativeAgo(last))
                    else stringResource(Res.string.never_synced), style = MaterialTheme.typography.bodyLarge)
                    Text(stringResource(Res.string.pending_count, status.pending), style = MaterialTheme.typography.bodyMedium)
                    server?.backend?.let { Text(stringResource(Res.string.backend_label, it), style = MaterialTheme.typography.bodySmall) }
                    if (!online) Text(stringResource(Res.string.offline_hint), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    problem(status, server)?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md)) {
                        Button(onClick = { scope.launch { syncNow() } }, enabled = !status.running) {
                            Icon(Icons.Rounded.Sync, null)
                            Text(" " + stringResource(Res.string.sync_now))
                        }
                        if (status.running) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    }
                }
            }

            work?.let { w ->
                SectionCard(title = stringResource(Res.string.work_list_title), icon = Icons.Rounded.Work, accent = BrainTheme.colors.lilac) {
                    Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(Res.string.work_list_setting), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                            Switch(checked = w.enabled, enabled = online, onCheckedChange = { on ->
                                scope.launch {
                                    try {
                                        api()?.setWork(on)
                                        work = api()?.work()
                                        message = null
                                    } catch (e: BrainApiException) { message = e.message.orEmpty() }
                                }
                            })
                        }
                        Text(stringResource(if (w.enabled && w.available == false) Res.string.work_list_unavailable else Res.string.work_list_setting_hint),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }

            SectionCard(title = stringResource(Res.string.lists_settings), icon = Icons.AutoMirrored.Rounded.List, accent = BrainTheme.colors.lilac) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    lists.forEach { l ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(l.name, style = MaterialTheme.typography.bodyLarge)
                                if (l.shared && l.owner != null) Text(stringResource(Res.string.shared_by, l.owner!!),
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                if (l.isShared) {
                                    MemberAvatars(l.members, me)
                                    // MY notifications for this list (§36.9): opt-in, never for my own changes
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Text(stringResource(Res.string.list_notify), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                                        Switch(checked = l.notify, enabled = online, onCheckedChange = { on ->
                                            scope.launch {
                                                try {
                                                    api()?.setNotify(l.id, on)
                                                    syncNow()
                                                    message = null
                                                } catch (e: BrainApiException) { message = e.message.orEmpty() }
                                            }
                                        })
                                    }
                                    // without ERI Task's own push the server falls back to Second Brain
                                    if (l.notify && !pushEnabled) Text(stringResource(Res.string.list_notify_in_brain),
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                            if (!l.shared) {
                                TextButton(onClick = { naming = l }, enabled = online) { Text(stringResource(Res.string.rename)) }
                                IconButton(onClick = { sharing = l }, enabled = online) { Icon(Icons.Rounded.Share, stringResource(Res.string.share)) }
                            }
                            Switch(checked = l.id !in hidden, onCheckedChange = { onSetHidden(l.id, !it) })
                        }
                    }
                    Text(stringResource(Res.string.list_visible), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    TextButton(onClick = { creating = true }, enabled = online) {
                        Icon(Icons.Rounded.Add, null); Text(" " + stringResource(Res.string.new_list))
                    }
                    TextButton(onClick = { creatingShared = true }, enabled = online) {
                        Icon(Icons.Rounded.People, null); Text(" " + stringResource(Res.string.shared_list_new))
                    }
                    if (!online) Text(stringResource(Res.string.online_only), style = MaterialTheme.typography.bodySmall)
                    message?.let { Text(stringResource(Res.string.failed, it), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                }
            }

            themePicker()

            notifications()

            // SPEC brain-assist §188.1: the person's notification channels, the same as on the web
            notifyChannels()

            reminders()

            account()
            Text(stringResource(Res.string.sync_model), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.fillMaxWidth().padding(horizontal = Space.sm))
        }
    }

    if (creating || naming != null) {
        var name by remember(naming) { mutableStateOf(naming?.name ?: "") }
        AlertDialog(
            onDismissRequest = { creating = false; naming = null },
            title = { Text(stringResource(if (naming != null) Res.string.rename else Res.string.new_list)) },
            text = { OutlinedTextField(value = name, onValueChange = { name = it }, singleLine = true, label = { Text(stringResource(Res.string.list_name)) }) },
            confirmButton = {
                TextButton(onClick = {
                    val target = naming
                    creating = false; naming = null
                    scope.launch {
                        try {
                            val api = api() ?: return@launch
                            if (target != null) api.renameList(target.id, name.trim(), null) else api.createList(name.trim(), null)
                            syncNow()
                            message = null
                        } catch (e: BrainApiException) {
                            message = e.message.orEmpty()
                        }
                    }
                }, enabled = name.isNotBlank()) { Text(stringResource(Res.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { creating = false; naming = null }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
    if (creatingShared) CreateSharedListDialog({ api() ?: throw BrainApiException(0, "network", "offline") }) { made ->
        creatingShared = false
        if (made) scope.launch { syncNow() }
    }
    sharing?.let { l -> ShareDialog(api, l, onDone = { sharing = null; scope.launch { syncNow() } }) }
}

@Composable
private fun problem(status: SyncStatus, server: TasksStatus?): String? {
    val error = status.error   // a local: SyncStatus lives in :core:sync, no smart cast across modules
    return when {
        server?.configured == false -> stringResource(Res.string.error_not_linked)
        error == null -> null
        error == "tasks.not_configured" -> stringResource(Res.string.error_not_linked)
        error.startsWith("auth.") || error == "no_token" -> stringResource(Res.string.error_auth)
        else -> stringResource(Res.string.error_generic, error)
    }
}

/** Who else of this server sees the list (Nextcloud calendar sharing), read-only or editing. */
@Composable
private fun ShareDialog(api: suspend () -> TasksApi?, list: LocalList, onDone: () -> Unit) {
    val scope = rememberCoroutineScope()
    var shares by remember { mutableStateOf<Shares?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val unsupported = stringResource(Res.string.share_unsupported)
    suspend fun load() {
        try {
            shares = api()?.shares(list.id)
        } catch (e: BrainApiException) {
            error = if (e.status == 501) unsupported else e.message
        }
    }
    LaunchedEffect(list.id) { load() }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(stringResource(Res.string.share_title, list.name)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                val s = shares
                if (s == null && error == null) CircularProgressIndicator(Modifier.size(24.dp))
                if (s != null && s.people.isEmpty()) Text(stringResource(Res.string.share_nobody))
                s?.people?.forEach { p ->
                    val cur = s.shares.firstOrNull { it.userId == p.userId }
                    val pending = s.pending.any { it.userId == p.userId }
                    Column {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(p.displayName.ifBlank { p.userId }, Modifier.weight(1f))
                            // not linked yet: shared as soon as they link Nextcloud (pending)
                            Switch(checked = cur != null || pending, enabled = p.shareable || !p.linked, onCheckedChange = { on ->
                                scope.launch {
                                    try {
                                        val api = api() ?: return@launch
                                        if (on) api.share(list.id, p.userId, write = true, whenLinked = !p.linked) else api.unshare(list.id, p.userId)
                                        load()
                                    } catch (e: BrainApiException) { error = e.message }
                                }
                            })
                        }
                        if (pending) Text(stringResource(Res.string.share_pending, p.displayName.ifBlank { p.userId }),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        else if (!p.shareable) Text(stringResource(Res.string.share_not_possible, p.displayName.ifBlank { p.userId }),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (cur != null) Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(Res.string.share_can_edit), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                            Switch(checked = cur.write, onCheckedChange = { w ->
                                scope.launch {
                                    try { api()?.share(list.id, p.userId, write = w); load() } catch (e: BrainApiException) { error = e.message }
                                }
                            })
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(Res.string.ok)) } },
    )
}
