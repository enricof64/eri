// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.filesui.FilesEnv
import java.awt.FileDialog
import java.awt.Frame
import java.io.File
import java.net.InetAddress
import java.text.DateFormat
import java.util.Date
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** What the sync engine can do today with this account, and the sentence for the person when it cannot. */
fun syncBlocker(c: MacConfig?, texts: MacTexts, engine: SyncEngine): String? = when {
    c == null -> texts.demoNoSync
    !engine.available -> texts.engineMissing
    FilesEndpoint.resolve(c.serverUrl, c.filesUrl) == null -> texts.notConfigured
    TransportPolicy.refusesAny(c.serverUrl, c.filesUrl, FilesEndpoint.resolve(c.serverUrl, c.filesUrl)) -> texts.plainHttpRefused
    !c.token.startsWith("erif_") -> texts.needsDeviceToken
    else -> null
}

/** "Folders on this Mac": the registered folders with the state the engine publishes, and the way to add one. */
@Composable
fun SyncScreen(env: FilesEnv, config: MacConfig?, demo: Boolean, texts: MacTexts, engine: SyncEngine) {
    val registry = remember(engine) { engine.registry }
    var folders by remember { mutableStateOf(registry.load()) }
    var statuses by remember { mutableStateOf(mapOf<String, SyncStatus>()) }
    var alive by remember { mutableStateOf(setOf<String>()) }
    var adding by remember { mutableStateOf(false) }
    var preset by remember { mutableStateOf<Preset?>(null) }
    var agentTick by remember { mutableStateOf(0) }
    var agentError by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val blocker = if (demo) texts.demoNoSync else syncBlocker(config, texts, engine)
    LaunchedEffect(Unit) {
        while (true) {
            val list = registry.load()
            val (st, up) = withContext(Dispatchers.IO) {
                val st = list.associate { it.dir to engine.status(it.dir) }
                val now = System.currentTimeMillis() / 1000
                st to list.filter { engine.isRunning(it.dir) || st[it.dir]?.fresh(now) == true }.map { it.dir }.toSet()
            }
            folders = list; statuses = st; alive = up
            delay(2_000)
        }
    }
    Column(Modifier.fillMaxSize().padding(24.dp)) {
        Text(texts.foldersTitle, style = MaterialTheme.typography.headlineSmall)
        Text(texts.foldersIntro, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(vertical = 8.dp))
        if (blocker != null) Text(blocker, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(bottom = 8.dp))
        agentError?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(bottom = 8.dp)) }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button({ adding = true }, enabled = blocker == null) { Text(texts.addFolder) }
            OutlinedButton({ preset = Preset.DOWNLOADS }, enabled = blocker == null) { Text(texts.presets.useDownloads) }
            OutlinedButton({ preset = Preset.DESKTOP }, enabled = blocker == null) { Text(texts.presets.useDesktop) }
        }
        if (folders.isEmpty()) Text(texts.noFolders, Modifier.padding(top = 16.dp), style = MaterialTheme.typography.bodyMedium)
        LazyColumn(Modifier.padding(top = 16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            items(folders, key = { it.dir }) { f ->
                FolderCard(f, statuses[f.dir] ?: SyncStatus(), texts, running = f.dir in alive,
                    agent = engine.launchAgents?.let { a -> AgentSwitch(agentTick >= 0 && a.isInstalled(f.dir)) { on -> scope.launch(Dispatchers.IO) { engine.setAgent(f.dir, on).onFailure { agentError = texts.agentFailed }; agentTick++ } } },
                    onAnswer = { a -> engine.answerMassDelete(f.dir, a) },
                    onRemove = { engine.remove(f.dir); folders = registry.load() },
                    onRelease = { path -> scope.launch(Dispatchers.IO) { engine.release(f.dir, path) } })
            }
        }
    }
    val chosen = preset
    if (chosen != null && config != null) PresetDialog(chosen, QuickSetup(engine, env.backend, deviceLabel = System.getenv("ERI_FILES_DEVICE_LABEL").orEmpty()), config, texts, onDone = { preset = null; folders = registry.load() })
    if (adding && config != null) AddFolder(env, config, texts, engine, onDone = { adding = false; folders = registry.load() })
}

/** The state of "keep in step when the app is closed" for a folder and the way to change it. */
class AgentSwitch(val on: Boolean, val set: (Boolean) -> Unit)

@Composable
private fun FolderCard(f: SyncFolder, s: SyncStatus, texts: MacTexts, running: Boolean, agent: AgentSwitch?, onAnswer: (MassAnswer) -> MassOutcome, onRemove: () -> Unit, onRelease: (String) -> Unit) {
    var shortcutMessage by remember { mutableStateOf<String?>(null) }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(f.dir, style = MaterialTheme.typography.titleSmall)
            Text("${texts.space}: ${f.space}", style = MaterialTheme.typography.bodySmall)
            val label = texts.state[s.state] ?: s.state
            Text(label, style = MaterialTheme.typography.bodyMedium, color = if (s.needsAttention) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface)
            val last = s.lastInStep?.let { DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(it * 1000)) } ?: texts.never
            Text("${texts.lastInStep}: $last", style = MaterialTheme.typography.bodySmall)
            val held = MassDeleteView.held(s)
            if (held != null) MassDeletePanel(held, texts.mass, onAnswer) else s.message?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            if (s.quarantined.isNotEmpty()) {
                Text(texts.waitingForYou, style = MaterialTheme.typography.labelMedium)
                s.quarantined.forEach { q ->
                    Row { Text("${q.path} (${q.why})", Modifier.weight(1f), style = MaterialTheme.typography.bodySmall); TextButton({ onRelease(q.path) }) { Text(texts.release) } }
                }
            }
            if (s.blocked.isNotEmpty()) {
                Text(texts.blockedFiles, style = MaterialTheme.typography.labelMedium)
                s.blocked.forEach { Text("${it.path} (${it.why})", style = MaterialTheme.typography.bodySmall) }
            }
            if (!running) Text("(eri-sync is not running)", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            if (agent != null) {
                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Checkbox(agent.on, { agent.set(it) }); Text(texts.keepWhenClosed, style = MaterialTheme.typography.bodySmall)
                }
                Text(texts.keepWhenClosedHint, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton({ runCatching { java.awt.Desktop.getDesktop().open(File(f.dir)) } }) { Text(texts.localFolderOpen) }
                OutlinedButton({ shortcutMessage = FinderShortcuts().createOnDesktop(File(f.dir)).fold({ texts.finder.shortcutDone }, { texts.finder.shortcutFailed }) }) { Text(texts.finder.desktopShortcut) }
                OutlinedButton(onRemove) { Text(texts.remove) }
            }
            shortcutMessage?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
            Text(texts.finder.sidebarHint, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun AddFolder(env: FilesEnv, config: MacConfig, texts: MacTexts, engine: SyncEngine, onDone: () -> Unit) {
    var spaces by remember { mutableStateOf(listOf<String>()) }
    var space by remember { mutableStateOf("") }
    var menu by remember { mutableStateOf(false) }
    var dir by remember { mutableStateOf("") }
    var adopt by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(Unit) {
        (env.repo.spaces() as? FilesLoad.Ready)?.data?.filter { !it.folderOnly }?.map { it.name }?.let { spaces = it; if (space.isEmpty()) space = it.firstOrNull().orEmpty() }
    }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(texts.addFolder) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row {
                    OutlinedButton({ menu = true }) { Text("${texts.space}: $space") }
                    DropdownMenu(menu, { menu = false }) { spaces.forEach { n -> DropdownMenuItem({ Text(n) }, { space = n; menu = false }) } }
                }
                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    OutlinedButton({ chooseFolder(texts.chooseFolder)?.let { dir = it } }) { Text(texts.chooseFolder) }
                    Text(dir, Modifier.padding(start = 8.dp), style = MaterialTheme.typography.bodySmall)
                }
                Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                    Checkbox(adopt, { adopt = it }); Text(texts.adopt, style = MaterialTheme.typography.bodySmall)
                }
                error?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            }
        },
        confirmButton = {
            Button(enabled = !busy && space.isNotEmpty() && dir.isNotEmpty(), onClick = {
                busy = true; error = null
                val url = FilesEndpoint.resolve(config.serverUrl, config.filesUrl).orEmpty()
                scope.launch {
                    val r = withContext(Dispatchers.IO) { engine.add(SyncFolder(dir, space, url), config.token, deviceName(), adopt, config.caFile) }
                    busy = false
                    r.onSuccess { onDone() }.onFailure { error = it.message }
                }
            }) { Text(texts.add) }
        },
        dismissButton = { TextButton(onDone) { Text(texts.cancel) } },
    )
}

/** One tap for Downloads or Desktop: what it will do, then the doing; a refusal is said in a sentence, never half done. */
@Composable
private fun PresetDialog(p: Preset, setup: QuickSetup, config: MacConfig, texts: MacTexts, onDone: () -> Unit) {
    val t = texts.presets
    var preview by remember { mutableStateOf<PresetPreview?>(null) }
    var space by remember { mutableStateOf<String?>(null) }
    var spaces by remember { mutableStateOf(listOf<String>()) }
    var menu by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    var finished by remember { mutableStateOf(false) }
    // Desktop only: the person's choice between the backup (the default, until they pick) and the two-way folder
    var twoWay by remember { mutableStateOf(false) }
    val direction = if (p == Preset.DESKTOP && twoWay) SyncDirection.TWO_WAY else p.direction
    val scope = rememberCoroutineScope()
    LaunchedEffect(p, space, direction) {
        val pv = withContext(Dispatchers.IO) { setup.preview(p, space, direction) }
        preview = pv
        if (pv.refusal == PresetRefusal.NO_PERSONAL_SPACE) spaces = withContext(Dispatchers.IO) { setup.writableSpaces() }
    }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(if (p == Preset.DOWNLOADS) t.useDownloads else t.useDesktop) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(if (p == Preset.DOWNLOADS) t.downloadsAbout else if (twoWay) t.desktopTwoWayAbout else t.desktopAbout, style = MaterialTheme.typography.bodyMedium)
                if (p == Preset.DESKTOP && !finished) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (!twoWay) Button({}, enabled = false) { Text(t.desktopBackup) } else OutlinedButton({ twoWay = false }) { Text(t.desktopBackup) }
                    if (twoWay) Button({}, enabled = false) { Text(t.desktopTwoWay) } else OutlinedButton({ twoWay = true }) { Text(t.desktopTwoWay) }
                }
                val pv = preview
                if (pv != null) {
                    Text(pv.dir, style = MaterialTheme.typography.bodySmall)
                    if (pv.refusal != null) {
                        Text(t.refusal[pv.refusal] ?: pv.refusal.name, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
                        if (pv.refusal == PresetRefusal.NO_PERSONAL_SPACE) Row {
                            OutlinedButton({ menu = true }) { Text(space ?: t.chooseSpace) }
                            DropdownMenu(menu, { menu = false }) { spaces.forEach { n -> DropdownMenuItem({ Text(n) }, { space = n; menu = false }) } }
                        }
                    } else {
                        Text("${t.where}: ${pv.space} / ${pv.remotePath}", style = MaterialTheme.typography.bodyMedium)
                        Text("${t.existing}: ${pv.existingFiles}", style = MaterialTheme.typography.bodySmall)
                        if (pv.examples.isNotEmpty()) Text("${t.examples}: ${pv.examples.joinToString(", ")}${if (pv.existingFiles - pv.ignored > pv.examples.size) ", ..." else ""}", style = MaterialTheme.typography.bodySmall)
                        if (pv.ignored > 0) Text("${t.ignoredCount}: ${pv.ignored}", style = MaterialTheme.typography.bodySmall)
                        if (pv.existingFiles > 0) Text(t.adoptNote, style = MaterialTheme.typography.labelSmall)
                    }
                }
                message?.let { Text(it, style = MaterialTheme.typography.bodyMedium, color = if (finished) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = {
            if (!finished) Button(enabled = !busy && preview?.ok == true, onClick = {
                busy = true; message = t.working
                scope.launch {
                    val r = withContext(Dispatchers.IO) { setup.setUp(p, config, deviceName(), space, direction = direction) }
                    busy = false
                    when (r) {
                        is PresetOutcome.Done -> { finished = true; message = if (r.alreadySetUp) t.alreadyDone else t.done }
                        is PresetOutcome.Refused -> message = t.refusal[r.reason] ?: r.reason.name
                    }
                }
            }) { Text(t.confirm) }
        },
        dismissButton = { TextButton(onDone) { Text(if (finished) t.close else texts.cancel) } },
    )
}

private fun deviceName(): String = runCatching { InetAddress.getLocalHost().hostName }.getOrNull()?.takeIf { it.isNotBlank() } ?: "mac"

private fun chooseFolder(title: String): String? {
    System.setProperty("apple.awt.fileDialogForDirectories", "true")
    return try {
        val d = FileDialog(null as Frame?, title, FileDialog.LOAD)
        d.isVisible = true
        d.directory?.let { dir -> File(dir, d.file ?: "").path.trimEnd('/') }
    } finally {
        System.setProperty("apple.awt.fileDialogForDirectories", "false")
    }
}
