// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.sync.DeviceLabel
import io.github.enricof64.eri.archive.sync.DownloadsArea
import io.github.enricof64.eri.archive.sync.NativeSync
import io.github.enricof64.eri.archive.sync.PassResult
import io.github.enricof64.eri.archive.sync.SyncFolder
import io.github.enricof64.eri.archive.sync.SyncPaths
import io.github.enricof64.eri.archive.sync.SyncRunner
import io.github.enricof64.eri.archive.sync.SyncSettings
import io.github.enricof64.eri.archive.sync.SyncState
import io.github.enricof64.eri.archive.sync.SyncWorker
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.NativeBackend
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.FileOp
import io.github.enricof64.eri.files.OpIds
import androidx.compose.material3.OutlinedTextField
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private fun stateText(r: PassResult): Int = when (r.state) {
    SyncState.NEVER -> R.string.sync_never
    SyncState.SYNCING -> R.string.sync_syncing
    SyncState.IDLE -> if (r.quarantined + r.blocked > 0) R.string.sync_idle_attention else R.string.sync_idle
    SyncState.WAITING -> R.string.sync_waiting
    SyncState.OFFLINE -> R.string.sync_offline
    SyncState.REVOKED -> R.string.sync_revoked
    SyncState.ROOT_MISSING -> R.string.sync_root_missing
    SyncState.NEEDS_CONFIRMATION -> R.string.sync_needs_confirmation
    SyncState.DISK_FULL -> R.string.sync_disk_full
    SyncState.NO_ENGINE -> R.string.sync_no_engine
    SyncState.ERROR -> R.string.sync_error
}

/** The «Sync folders» block of the home screen: one line with the state, «Sync now», and the way to turn it off. */
@Composable
internal fun SyncCard(app: ArchiveContainer, setup: () -> Unit, downloads: () -> Unit = {}) {
    val ctx = LocalContext.current
    var tick by remember { mutableStateOf(0) }
    val folder = remember(tick) { app.sync.folder() }
    var result by remember { mutableStateOf<PassResult?>(null) }
    LaunchedEffect(folder, tick) {
        result = folder?.let { f -> withContext(Dispatchers.IO) { SyncRunner(NativeSync).status(f) } }
    }
    Text(stringResource(R.string.sync_title), style = MaterialTheme.typography.titleMedium)
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (folder == null) {
                Text(stringResource(R.string.sync_none), style = MaterialTheme.typography.bodyMedium)
                Button(setup, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.sync_setup_open)) }
            } else {
                Text(stringResource(R.string.sync_folder_line, folder.dir.substringAfterLast('/'), folder.space), style = MaterialTheme.typography.titleMedium)
                result?.let {
                    Text(stringResource(stateText(it)), style = MaterialTheme.typography.bodyMedium)
                    if (it.kept > 0) Text(stringResource(R.string.sync_kept, it.kept), style = MaterialTheme.typography.bodyMedium)
                }
                OutlinedButton(downloads, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.dl_open)) }
                Button({ SyncWorker.now(ctx, app.sync.settings()); tick++ }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.sync_now)) }
                OutlinedButton({ SyncWorker.cancel(ctx); app.sync.remove(); tick++ }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.sync_remove)) }
                Text(stringResource(R.string.sync_remove_note), style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

/** Pair the phone's Download folder with a space of ERI Files: pick the space, the rules, start. Nothing is uploaded before this tap. */
@Composable
internal fun SyncSetup(app: ArchiveContainer, back: () -> Unit) {
    val ctx = LocalContext.current
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val active = profiles.active
    var spaces by remember { mutableStateOf<List<Space>?>(null) }
    var failed by remember { mutableStateOf(false) }
    var wifiOnly by remember { mutableStateOf(true) }
    var charging by remember { mutableStateOf(false) }
    var token by remember { mutableStateOf("") }
    // the space the person tapped: the next step says what the first pass will do with the files already in Download
    var chosen by remember { mutableStateOf<Space?>(null) }
    var label by remember { mutableStateOf(DeviceLabel.DEFAULT) }
    val scope = rememberCoroutineScope()
    var busy by remember { mutableStateOf(false) }
    BackHandler { if (chosen != null) chosen = null else back() }
    LaunchedEffect(active?.id) {
        val p = active ?: return@LaunchedEffect
        token = app.profiles.token(p.id).orEmpty()
        val base = FilesEndpoint.resolve(p) ?: return@LaunchedEffect
        if (!token.startsWith("erif_")) return@LaunchedEffect
        runCatching { NativeBackend(base, { token }, app.http).spaces().filter { it.writable } }
            .onSuccess { spaces = it }.onFailure { failed = true }
    }
    val access = app.roots.accessMode()
    val primary = remember { app.roots.roots().firstOrNull { it.kind == RootKind.PHONE }?.path }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.sync_setup_title), style = MaterialTheme.typography.headlineSmall)
        Text(stringResource(R.string.sync_setup_intro), style = MaterialTheme.typography.bodyLarge)
        when {
            active == null || (token.isNotEmpty() && !token.startsWith("erif_")) ->
                Text(stringResource(R.string.sync_needs_token), style = MaterialTheme.typography.bodyLarge)
            access != AccessMode.ALL_FILES || primary == null -> Text(stringResource(R.string.sync_needs_access), style = MaterialTheme.typography.bodyLarge)
            failed -> Text(stringResource(R.string.paste_unreachable), style = MaterialTheme.typography.bodyLarge)
            spaces == null -> Text(stringResource(R.string.sync_loading))
            spaces.orEmpty().isEmpty() -> Text(stringResource(R.string.sync_no_space), style = MaterialTheme.typography.bodyLarge)
            chosen != null -> {
                val sp = chosen!!
                val dir = SyncPaths.downloads(primary!!)
                val (count, bytes) = remember(dir) { SyncPaths.summary(java.io.File(dir)) }
                fun start(adopt: Boolean) {
                    val settings = SyncSettings(wifiOnly, charging)
                    val device = Build.MODEL.orEmpty().lowercase().replace(Regex("[^a-z0-9]+"), "-").trim('-').ifEmpty { "phone" }
                    val clean = DeviceLabel.clean(label)
                    val state = java.io.File(ctx.filesDir, "sync-state/" + sp.name.filter { it.isLetterOrDigit() || it == '-' } + "-" + clean.filter { it.isLetterOrDigit() }).path
                    val base = FilesEndpoint.resolve(active!!) ?: return
                    busy = true
                    scope.launch {
                        // the folders must exist before the engine looks them up: Downloads, then Downloads/<label> (an existing one is fine)
                        runCatching {
                            val b = NativeBackend(base, { token }, app.http)
                            b.apply(sp.name, listOf(FileOp.Mkdir(OpIds.newId(), DownloadsArea.ROOT)))
                            b.apply(sp.name, listOf(FileOp.Mkdir(OpIds.newId(), DownloadsArea.folderFor(clean))))
                        }
                        app.sync.save(SyncFolder(dir, sp.name, device, active.id, clean, state), adopt)
                        app.sync.saveSettings(settings)
                        SyncWorker.schedule(ctx, settings)
                        SyncWorker.now(ctx, settings)
                        busy = false
                        back()
                    }
                }
                OutlinedTextField(label, { label = it.take(24) }, singleLine = true, label = { Text(stringResource(R.string.dl_label)) }, modifier = Modifier.fillMaxWidth())
                Text(stringResource(R.string.dl_label_note), style = MaterialTheme.typography.bodySmall)
                Text(stringResource(R.string.sync_confirm_intro, sp.name), style = MaterialTheme.typography.bodyLarge)
                Text(stringResource(R.string.sync_confirm_count, count, StorageRules.size(bytes)), style = MaterialTheme.typography.titleMedium)
                Button({ start(true) }, Modifier.fillMaxWidth().heightIn(min = BigTarget), enabled = !busy) { Text(stringResource(R.string.sync_confirm_send)) }
                OutlinedButton({ start(false) }, Modifier.fillMaxWidth().heightIn(min = BigTarget), enabled = !busy) { Text(stringResource(R.string.sync_confirm_keep)) }
                Text(stringResource(R.string.sync_confirm_keep_note), style = MaterialTheme.typography.bodySmall)
            }
            else -> {
                SwitchRow(stringResource(R.string.sync_wifi_only), wifiOnly) { wifiOnly = it }
                SwitchRow(stringResource(R.string.sync_charging_only), charging) { charging = it }
                Text(stringResource(R.string.sync_pick_space), style = MaterialTheme.typography.titleMedium)
                spaces.orEmpty().forEach { sp ->
                    OutlinedButton({ chosen = sp }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(sp.name) }
                }
            }
        }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}

@Composable
private fun SwitchRow(label: String, on: Boolean, set: (Boolean) -> Unit) {
    androidx.compose.foundation.layout.Row(Modifier.fillMaxWidth().heightIn(min = BigTarget), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
        Switch(on, set)
    }
}
