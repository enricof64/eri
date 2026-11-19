package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.tasks.ui.TasksModel
import io.github.enricof64.eri.tasks.ui.TasksState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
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
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.core.sync.SyncStatus
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.tasks.data.TasksStatus
import io.github.enricof64.eri.tasks.data.WorkTasks
import io.github.enricof64.eri.tasks.domain.TaskBoard
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.launch
import kotlinx.datetime.toLocalDateTime
import org.jetbrains.compose.resources.stringResource
import kotlin.time.Instant

/**
 * Settings (as Android's, the parts iOS has): the sync (last sync, what waits, the store, «Sync now»), the lists with the
 * per-list notification switch of the shared ones, and the reminders section ([reminders], null = not offered).
 */
@Composable
internal fun TaskSettingsScreen(env: TasksEnv, model: TasksModel, onBack: () -> Unit, reminders: (@Composable () -> Unit)? = null, onWorkChanged: (WorkTasks) -> Unit = {}) {
    val c = BrainTheme.colors
    val st by model.state.collectAsState()
    val status = env.sync?.status?.collectAsState()?.value
    val scope = rememberCoroutineScope()
    var server by remember { mutableStateOf<TasksStatus?>(null) }
    var message by remember { mutableStateOf<String?>(null) }
    var work by remember { mutableStateOf<WorkTasks?>(null) }
    val workFailed = stringResource(Res.string.work_list_failed, "%s")
    LaunchedEffect(env) {
        env.sync?.refresh()
        server = runCatching { env.api?.invoke()?.status() }.getOrNull()
        work = runCatching { env.api?.invoke()?.work() }.getOrNull()
    }
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back), tint = c.t1) }
            Text(stringResource(Res.string.settings), style = BrainType.cardTitle, color = c.t1)
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            BrainCard {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(stringResource(Res.string.sync), style = BrainType.cardTitle, color = c.t1)
                    val last = status?.lastSyncAt
                    Text(
                        if (last != null) {
                            val dt = Instant.fromEpochMilliseconds(last).toLocalDateTime(env.zone())
                            stringResource(Res.string.last_sync, dayLabel(dt.date) + " " + hhmm(dt.hour, dt.minute))
                        } else stringResource(Res.string.never_synced),
                        style = BrainType.body, color = c.t1,
                    )
                    Text(stringResource(Res.string.pending_count, status?.pending ?: 0), style = BrainType.bodySmall, color = c.t2)
                    server?.backend?.let { Text(stringResource(Res.string.backend_label, it), style = BrainType.meta, color = c.t3) }
                    if (status?.offline == true) Text(stringResource(Res.string.offline_hint), style = BrainType.meta, color = c.t3)
                    problem(status, server)?.let { Text(it, style = BrainType.meta, color = c.rose) }
                    if (env.sync != null) Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        BrainButton(stringResource(Res.string.sync_now), onClick = { scope.launch { env.sync.syncNow(force = true) } }, icon = Icons.Rounded.Sync,
                            enabled = status?.running != true)
                    }
                }
            }
            work?.let { w ->
                BrainCard {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text(stringResource(Res.string.work_list_setting), Modifier.weight(1f), style = BrainType.body, color = c.t1)
                            BrainSwitch(w.enabled, enabled = env.api != null, onCheckedChange = { on ->
                                scope.launch {
                                    try {
                                        env.api?.invoke()?.setWork(on)
                                        val fresh = env.api?.invoke()?.work()
                                        if (fresh != null) { work = fresh; onWorkChanged(fresh) }
                                        message = null
                                    } catch (e: Exception) { message = workFailed.replace("%s", (e as? BrainApiException)?.message ?: e.message ?: "?") }
                                }
                            })
                        }
                        Text(stringResource(if (w.enabled && w.available == false) Res.string.work_list_unavailable else Res.string.work_list_setting_hint), style = BrainType.meta, color = c.t3)
                    }
                }
            }
            BrainCard {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(stringResource(Res.string.lists_settings), style = BrainType.cardTitle, color = c.t1)
                    st.lists.forEach { l ->
                        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                Box(Modifier.size(9.dp).clip(CircleShape).background(listDot(l)))
                                Text(l.name, style = BrainType.body, color = c.t1)
                            }
                            if (l.isShared) Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(stringResource(Res.string.list_notify), Modifier.weight(1f), style = BrainType.bodySmall, color = c.t2)
                                BrainSwitch(l.notify, enabled = env.api != null, onCheckedChange = { on ->
                                    scope.launch {
                                        try {
                                            env.api?.invoke()?.setNotify(l.id, on)
                                            env.sync?.syncNow(force = true)
                                            message = null
                                        } catch (e: Exception) { message = e.message }
                                    }
                                })
                            }
                        }
                    }
                    Text(stringResource(Res.string.settings_lists_hint), style = BrainType.meta, color = c.t3)
                    message?.let { Text(it, style = BrainType.meta, color = c.rose) }
                }
            }
            env.reminders?.let { RemindersCard(it) }
            reminders?.invoke()
            env.accountSection?.invoke()
            Box(Modifier.padding(bottom = 24.dp))
        }
    }
}

/** What went wrong with the sync, in words (Android's `problem`). */
@Composable
internal fun problem(status: SyncStatus?, server: TasksStatus?): String? = when {
    server != null && !server.configured -> stringResource(Res.string.error_not_linked)
    status?.error == "tasks.not_configured" -> stringResource(Res.string.error_not_linked)
    status?.error == "unauthorized" || status?.error == "no_token" -> stringResource(Res.string.error_auth)
    status?.error != null && status.error != "network" -> stringResource(Res.string.error_generic, status.error.orEmpty())
    else -> null
}
