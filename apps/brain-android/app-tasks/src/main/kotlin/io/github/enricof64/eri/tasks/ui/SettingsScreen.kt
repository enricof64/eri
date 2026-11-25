package io.github.enricof64.eri.tasks.ui

import io.github.enricof64.eri.tasks.screens.MemberAvatars
import io.github.enricof64.eri.tasks.screens.CreateSharedListDialog
import io.github.enricof64.eri.tasks.screens.accent
import android.Manifest
import android.os.Build
import android.text.format.DateUtils
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.TasksContainer
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.Shares
import io.github.enricof64.eri.tasks.data.TasksStatus
import io.github.enricof64.eri.tasks.push.TasksPushManager
import io.github.enricof64.eri.tasks.reminders.ReminderScheduler
import io.github.enricof64.eri.tasks.sync.SyncCoordinator
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.components.SectionCard
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

/** Sync, lists (show/hide, new, rename, share), reminder permissions, account. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    app: TasksContainer,
    profile: Profile,
    vm: TasksViewModel,
    account: AccountViewModel,
    sync: SyncCoordinator,
    status: SyncStatus,
    online: Boolean,
    onBack: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    val ctx = LocalContext.current
    var server by remember { mutableStateOf<TasksStatus?>(null) }
    var sharing by remember { mutableStateOf<LocalList?>(null) }
    var naming by remember { mutableStateOf<LocalList?>(null) }
    var creating by remember { mutableStateOf(false) }
    var creatingShared by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    val ui by vm.ui.collectAsStateWithLifecycle()
    val push by TasksPushManager.state.collectAsStateWithLifecycle()
    LaunchedEffect(profile.id, online) {
        sync.refresh()
        if (online) server = runCatching { app.api()?.status() }.getOrNull()
    }
    // SPEC §79: «Lavoro: assegnati a me» (opt-in; null = an older server without the list)
    var work by remember { mutableStateOf<io.github.enricof64.eri.tasks.data.WorkTasks?>(null) }
    LaunchedEffect(profile.id, online) { if (online) work = runCatching { app.api()?.work() }.getOrNull() }
    val notif = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    val failed = stringResource(R.string.failed)

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(R.string.settings)) },
                navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back)) } },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            )
        },
        containerColor = MaterialTheme.colorScheme.background,
    ) { pad ->
        Column(
            Modifier.fillMaxSize().padding(pad).verticalScroll(rememberScrollState()).padding(Space.lg),
            verticalArrangement = Arrangement.spacedBy(Space.lg),
        ) {
            SectionCard(title = stringResource(R.string.sync), icon = Icons.Rounded.Sync, accent = BrainColors.Aqua) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    val last = status.lastSyncAt
                    Text(if (last != null) stringResource(R.string.last_sync,
                        DateUtils.getRelativeTimeSpanString(last, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString())
                    else stringResource(R.string.never_synced), style = MaterialTheme.typography.bodyLarge)
                    Text(stringResource(R.string.pending_count, status.pending), style = MaterialTheme.typography.bodyMedium)
                    server?.backend?.let { Text(stringResource(R.string.backend_label, it), style = MaterialTheme.typography.bodySmall) }
                    if (!online) Text(stringResource(R.string.offline_hint), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    problem(status, server)?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md)) {
                        Button(onClick = { scope.launch { sync.syncNow(force = true) } }, enabled = !status.running) {
                            Icon(Icons.Rounded.Sync, null)
                            Text(" " + stringResource(R.string.sync_now))
                        }
                        if (status.running) CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    }
                }
            }

            work?.let { w ->
                SectionCard(title = stringResource(R.string.work_list_title), icon = Icons.Rounded.Work, accent = BrainColors.Lilac) {
                    Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(R.string.work_list_setting), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                            Switch(checked = w.enabled, enabled = online, onCheckedChange = { on ->
                                scope.launch {
                                    try {
                                        app.api()?.setWork(on)
                                        work = app.api()?.work()
                                        message = null
                                    } catch (e: BrainApiException) { message = failed.format(e.message) }
                                }
                            })
                        }
                        Text(stringResource(if (w.enabled && w.available == false) R.string.work_list_unavailable else R.string.work_list_setting_hint),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }

            SectionCard(title = stringResource(R.string.lists_settings), icon = Icons.AutoMirrored.Rounded.List, accent = BrainColors.Lilac) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    ui.lists.forEach { l ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(l.name, style = MaterialTheme.typography.bodyLarge)
                                if (l.shared && l.owner != null) Text(stringResource(R.string.shared_by, l.owner!!),
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                if (l.isShared) {
                                    MemberAvatars(l.members, ui.me)
                                    // MY notifications for this list (§36.9): opt-in, never for my own changes
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Text(stringResource(R.string.list_notify), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                                        Switch(checked = l.notify, enabled = online, onCheckedChange = { on ->
                                            scope.launch {
                                                try {
                                                    app.api()?.setNotify(l.id, on)
                                                    sync.syncNow(force = true)
                                                    message = null
                                                } catch (e: BrainApiException) { message = failed.format(e.message) }
                                            }
                                        })
                                    }
                                    // without ERI Task's own push the server falls back to Second Brain
                                    if (l.notify && !push.enabled) Text(stringResource(R.string.list_notify_in_brain),
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                }
                            }
                            if (!l.shared) {
                                TextButton(onClick = { naming = l }, enabled = online) { Text(stringResource(R.string.rename)) }
                                IconButton(onClick = { sharing = l }, enabled = online) { Icon(Icons.Rounded.Share, stringResource(R.string.share)) }
                            }
                            Switch(checked = l.id !in ui.hidden, onCheckedChange = { vm.setHidden(l.id, !it) })
                        }
                    }
                    Text(stringResource(R.string.list_visible), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    TextButton(onClick = { creating = true }, enabled = online) {
                        Icon(Icons.Rounded.Add, null); Text(" " + stringResource(R.string.new_list))
                    }
                    TextButton(onClick = { creatingShared = true }, enabled = online) {
                        Icon(Icons.Rounded.People, null); Text(" " + stringResource(R.string.shared_list_new))
                    }
                    if (!online) Text(stringResource(R.string.online_only), style = MaterialTheme.typography.bodySmall)
                    message?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
                }
            }

            io.github.enricof64.eri.ui.components.BrainThemePicker()

            NotificationsSection()

            // SPEC brain-assist §188.1: the person's notification channels, the same as on the web
            io.github.enricof64.eri.ui.prefs.NotifyPrefsCard(app.profiles, app.http)

            SectionCard(title = stringResource(R.string.reminders_settings), icon = Icons.Rounded.Alarm, accent = BrainColors.Amber) {
                Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.notifications_on), Modifier.weight(1f))
                        val on = ReminderScheduler.notificationsAllowed(ctx)
                        if (on) Text("✓") else TextButton(onClick = {
                            if (Build.VERSION.SDK_INT >= 33) notif.launch(Manifest.permission.POST_NOTIFICATIONS)
                        }) { Text(stringResource(R.string.allow)) }
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(R.string.exact_on), Modifier.weight(1f))
                        if (ReminderScheduler.canExact(ctx)) Text("✓")
                        else TextButton(onClick = { ctx.startActivity(ReminderScheduler.exactSettingsIntent(ctx)) }) { Text(stringResource(R.string.allow)) }
                    }
                }
            }

            AccountSection(account, online, lastSyncAt = status.lastSyncAt)
            Text(stringResource(R.string.sync_model), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.fillMaxWidth().padding(horizontal = Space.sm))
        }
    }

    if (creating || naming != null) {
        var name by remember(naming) { mutableStateOf(naming?.name ?: "") }
        AlertDialog(
            onDismissRequest = { creating = false; naming = null },
            title = { Text(stringResource(if (naming != null) R.string.rename else R.string.new_list)) },
            text = { OutlinedTextField(value = name, onValueChange = { name = it }, singleLine = true, label = { Text(stringResource(R.string.list_name)) }) },
            confirmButton = {
                TextButton(onClick = {
                    val target = naming
                    creating = false; naming = null
                    scope.launch {
                        try {
                            val api = app.api() ?: return@launch
                            if (target != null) api.renameList(target.id, name.trim(), null) else api.createList(name.trim(), null)
                            sync.syncNow(force = true)
                            message = null
                        } catch (e: BrainApiException) {
                            message = failed.format(e.message)
                        }
                    }
                }, enabled = name.isNotBlank()) { Text(stringResource(R.string.ok)) }
            },
            dismissButton = { TextButton(onClick = { creating = false; naming = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
    if (creatingShared) CreateSharedListDialog(app.screenApi) { made ->
        creatingShared = false
        if (made) scope.launch { sync.syncNow(force = true) }
    }
    sharing?.let { l -> ShareDialog(app, l, onDone = { sharing = null; scope.launch { sync.syncNow(force = true) } }) }
}

@Composable
private fun problem(status: SyncStatus, server: TasksStatus?): String? {
    val error = status.error   // a local: SyncStatus lives in :core:sync, no smart cast across modules
    return when {
        server?.configured == false -> stringResource(R.string.error_not_linked)
        error == null -> null
        error == "tasks.not_configured" -> stringResource(R.string.error_not_linked)
        error.startsWith("auth.") || error == "no_token" -> stringResource(R.string.error_auth)
        else -> stringResource(R.string.error_generic, error)
    }
}

/** Who else of this server sees the list (Nextcloud calendar sharing), read-only or editing. */
@Composable
private fun ShareDialog(app: TasksContainer, list: LocalList, onDone: () -> Unit) {
    val scope = rememberCoroutineScope()
    var shares by remember { mutableStateOf<Shares?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    val unsupported = stringResource(R.string.share_unsupported)
    suspend fun load() {
        try {
            shares = app.api()?.shares(list.id)
        } catch (e: BrainApiException) {
            error = if (e.status == 501) unsupported else e.message
        }
    }
    LaunchedEffect(list.id) { load() }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(stringResource(R.string.share_title, list.name)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                val s = shares
                if (s == null && error == null) CircularProgressIndicator(Modifier.size(24.dp))
                if (s != null && s.people.isEmpty()) Text(stringResource(R.string.share_nobody))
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
                                        val api = app.api() ?: return@launch
                                        if (on) api.share(list.id, p.userId, write = true, whenLinked = !p.linked) else api.unshare(list.id, p.userId)
                                        load()
                                    } catch (e: BrainApiException) { error = e.message }
                                }
                            })
                        }
                        if (pending) Text(stringResource(R.string.share_pending, p.displayName.ifBlank { p.userId }),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        else if (!p.shareable) Text(stringResource(R.string.share_not_possible, p.displayName.ifBlank { p.userId }),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        if (cur != null) Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(R.string.share_can_edit), Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                            Switch(checked = cur.write, onCheckedChange = { w ->
                                scope.launch {
                                    try { app.api()?.share(list.id, p.userId, write = w); load() } catch (e: BrainApiException) { error = e.message }
                                }
                            })
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(R.string.ok)) } },
    )
}
