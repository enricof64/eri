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
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.TextButton
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import io.github.enricof64.eri.archive.sync.MassAnswer
import io.github.enricof64.eri.archive.sync.MassDelete
import io.github.enricof64.eri.archive.sync.MassDeleteView
import io.github.enricof64.eri.archive.sync.MassOutcome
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
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.files.DeviceLabel
import io.github.enricof64.eri.files.DownloadsRemote
import io.github.enricof64.eri.archive.sync.Conflicts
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
internal fun SyncCard(app: ArchiveContainer, setup: () -> Unit, downloads: () -> Unit = {}, conflicts: () -> Unit = {}, massReview: () -> Unit = {}) {
    val ctx = LocalContext.current
    var tick by remember { mutableStateOf(0) }
    val folder = remember(tick) { app.sync.folder() }
    var result by remember { mutableStateOf<PassResult?>(null) }
    var conflictCount by remember { mutableStateOf(0) }
    var rules by remember(tick) { mutableStateOf(app.sync.settings()) }
    LaunchedEffect(folder, tick) {
        result = folder?.let { f -> withContext(Dispatchers.IO) { SyncRunner(NativeSync).status(f) } }
        conflictCount = folder?.let { f -> withContext(Dispatchers.IO) { Conflicts.find(java.io.File(f.dir)).size } } ?: 0
    }
    Text(stringResource(R.string.sync_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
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
                    // a held set of deletions: never a dead end, the way to answer is one tap away
                    if (it.massDelete != null) Button(massReview, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.mass_review)) }
                }
                if (conflictCount > 0) {
                    Text(pluralStringResource(R.plurals.sync_conflicts_n, conflictCount, conflictCount), style = MaterialTheme.typography.bodyMedium)
                    OutlinedButton(conflicts, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.sync_conflicts_open)) }
                }
                OutlinedButton(downloads, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.dl_open)) }
                // the rules of the sync, changed here and kept at once (Wi-Fi only is the default, nothing else is on by default but the large-file rule)
                fun change(s: SyncSettings) { rules = s; app.sync.saveSettings(s); SyncWorker.schedule(ctx, s) }
                SwitchRow(stringResource(R.string.sync_wifi_only), rules.wifiOnly) { change(rules.copy(wifiOnly = it)) }
                SwitchRow(stringResource(R.string.sync_charging_only), rules.chargingOnly) { change(rules.copy(chargingOnly = it)) }
                if (!rules.wifiOnly) SwitchRow(stringResource(R.string.sync_large_wifi), rules.largeFilesOnWifi) { change(rules.copy(largeFilesOnWifi = it)) }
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
    var label by remember { mutableStateOf(DeviceLabel.ANDROID) }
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
                    val clean = DeviceLabel.clean(label, DeviceLabel.ANDROID)
                    val state = java.io.File(ctx.filesDir, "sync-state/" + sp.name.filter { it.isLetterOrDigit() || it == '-' } + "-" + clean.filter { it.isLetterOrDigit() }).path
                    val base = FilesEndpoint.resolve(active!!) ?: return
                    busy = true
                    scope.launch {
                        // the folders must exist before the engine looks them up: Da sistemare, Downloads, then <label> (an existing one is fine)
                        runCatching {
                            val b = NativeBackend(base, { token }, app.http)
                            DownloadsRemote.ensureDeviceFolder(b, sp.name, clean, DeviceLabel.ANDROID)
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

/** The copies the engine set aside when two devices changed the same file: keep one as a file of its own, or move it to the trash. Nothing is replaced. */
@Composable
internal fun ConflictsScreen(app: ArchiveContainer, back: () -> Unit) {
    val folder = remember { app.sync.folder() }
    var list by remember { mutableStateOf<List<io.github.enricof64.eri.archive.sync.ConflictFile>?>(null) }
    var tick by remember { mutableStateOf(0) }
    var failed by remember { mutableStateOf(false) }
    BackHandler(onBack = back)
    LaunchedEffect(tick) { list = folder?.let { f -> withContext(Dispatchers.IO) { Conflicts.find(java.io.File(f.dir)) } }.orEmpty() }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.sync_conflicts_title), style = MaterialTheme.typography.headlineSmall)
        Text(stringResource(R.string.sync_conflicts_intro), style = MaterialTheme.typography.bodyMedium)
        if (failed) Text(stringResource(R.string.ops_why_other), style = MaterialTheme.typography.bodyLarge)
        val l = list
        when {
            l == null -> Text(stringResource(R.string.sync_loading))
            l.isEmpty() -> Text(stringResource(R.string.sync_conflicts_none), style = MaterialTheme.typography.bodyLarge)
            else -> androidx.compose.foundation.lazy.LazyColumn(Modifier.fillMaxWidth().weight(1f), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                items(l.size, key = { l[it].file.path }) { i ->
                    val c = l[i]
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(c.originalName, style = MaterialTheme.typography.titleMedium)
                        Text(c.file.name, style = MaterialTheme.typography.bodySmall)
                        androidx.compose.foundation.layout.Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton({ failed = Conflicts.keepAsFile(c) == null; tick++ }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.sync_conflicts_keep)) }
                            OutlinedButton({ failed = app.trash.moveIn(c.file) == null; tick++ }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_move)) }
                        }
                    }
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

/** The deletions the engine holds for a person: what they are, why, and two answers. Restore is the filled button (nothing is lost); Confirm asks twice. */
@Composable
internal fun MassDeleteScreen(app: ArchiveContainer, back: () -> Unit) {
    val folder = remember { app.sync.folder() }
    var result by remember { mutableStateOf<PassResult?>(null) }
    var sure by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<Int?>(null) }
    var shown by remember { mutableStateOf<MassDelete?>(null) }
    val scope = rememberCoroutineScope()
    BackHandler(onBack = back)
    // the status is read again while the screen is open: another set is redrawn, and a half-made confirmation of the old one is dropped
    LaunchedEffect(folder) {
        while (folder != null) {
            val r = withContext(Dispatchers.IO) { SyncRunner(NativeSync).status(folder) }
            result = r
            val now = r.massDelete
            if (shown != null && now != null && !MassDeleteView.sameSet(shown, now)) { sure = false; note = R.string.mass_changed }
            if (now != null) shown = now
            kotlinx.coroutines.delay(3_000)
        }
    }
    fun answer(a: (String) -> MassAnswer, m: MassDelete) {
        val f = folder ?: return
        busy = true; note = R.string.mass_working
        scope.launch {
            val out = withContext(Dispatchers.IO) {
                val profile = app.profiles.state.value.profiles.firstOrNull { it.id == f.profileId }
                val url = profile?.let { FilesEndpoint.resolve(it) }
                val token = profile?.let { app.profiles.token(it.id) }.orEmpty()
                if (url == null || !token.startsWith("erif_")) null else SyncRunner(NativeSync).answer(f, url, token, a(m.digest))
            }
            busy = false
            if (out != null) result = out
            note = when (out?.let { MassOutcome.of(it) }) {
                MassOutcome.APPLIED -> R.string.mass_applied
                MassOutcome.HELD_AGAIN -> R.string.mass_held_again
                MassOutcome.CHANGED -> R.string.mass_changed
                MassOutcome.BUSY -> R.string.mass_busy
                else -> R.string.mass_failed
            }
            if (out != null && out.state != SyncState.NEEDS_CONFIRMATION) shown = null
        }
    }
    val m = result?.massDelete
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.mass_title), style = MaterialTheme.typography.headlineSmall, modifier = Modifier.semantics { heading() })
        if (m != null) {
            val head = when (MassDeleteView.side(m)) {
                MassDeleteView.Side.SERVER -> pluralStringResource(R.plurals.mass_from_server, m.count, m.count)
                MassDeleteView.Side.HERE -> pluralStringResource(R.plurals.mass_from_here, m.count, m.count)
                MassDeleteView.Side.BOTH -> pluralStringResource(R.plurals.mass_from_both, m.count, m.count, m.onServer, m.here)
            }
            Text(head, style = MaterialTheme.typography.titleMedium)
            val why = stringResource(when (m.why) {
                "share" -> R.string.mass_why_share
                "cap" -> R.string.mass_why_cap
                "window" -> R.string.mass_why_window
                "resync" -> R.string.mass_why_resync
                else -> R.string.mass_why_other
            })
            Text((if (m.percent > 0) stringResource(R.string.mass_share, m.percent) + " " else "") + why, style = MaterialTheme.typography.bodyLarge)
            val (first, more) = MassDeleteView.listed(m)
            val listLabel = stringResource(R.string.mass_list)
            Column(Modifier.semantics { contentDescription = listLabel }, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                first.forEach { p ->
                    val name = MassDeleteView.elide(p.path)
                    Text(if (p.isDir) stringResource(R.string.mass_folder_files, name, p.files) else name, style = MaterialTheme.typography.bodyMedium)
                }
                if (more > 0) Text(stringResource(R.string.mass_more, more), style = MaterialTheme.typography.bodyMedium)
            }
            Button({ answer({ MassAnswer.Restore(it) }, m) }, Modifier.fillMaxWidth().heightIn(min = BigTarget), enabled = !busy) { Text(stringResource(R.string.mass_restore)) }
            Text(stringResource(R.string.mass_restore_hint), style = MaterialTheme.typography.bodySmall)
            OutlinedButton(
                { sure = true }, Modifier.fillMaxWidth().heightIn(min = BigTarget), enabled = !busy,
                colors = ButtonDefaults.outlinedButtonColors(contentColor = MaterialTheme.colorScheme.error),
            ) { Text(stringResource(R.string.mass_confirm)) }
            Text(stringResource(R.string.mass_confirm_hint), style = MaterialTheme.typography.bodySmall)
            if (sure) AlertDialog(
                onDismissRequest = { sure = false },
                title = { Text(pluralStringResource(R.plurals.mass_sure_title, m.count, m.count), Modifier.semantics { heading() }) },
                text = { Text(pluralStringResource(R.plurals.mass_sure_body, m.count, m.count)) },
                confirmButton = {
                    Button(
                        { sure = false; answer({ MassAnswer.Confirm(it) }, m) }, Modifier.heightIn(min = BigTarget),
                        colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error, contentColor = MaterialTheme.colorScheme.onError),
                    ) { Text(pluralStringResource(R.plurals.mass_sure_do, m.count, m.count)) }
                },
                dismissButton = { TextButton({ sure = false }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.mass_sure_back)) } },
            )
        }
        if (m == null && note == null) Text(stringResource(R.string.mass_none), style = MaterialTheme.typography.bodyLarge)
        note?.let { Text(stringResource(it), style = MaterialTheme.typography.bodyLarge, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}
