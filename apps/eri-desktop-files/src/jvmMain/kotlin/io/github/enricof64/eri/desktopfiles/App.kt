// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Logout
import androidx.compose.material.icons.filled.Notifications
import androidx.compose.material.icons.filled.Sync
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.TextButton
import androidx.compose.ui.Alignment
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.filesui.FilesRoot
import io.github.enricof64.eri.filesui.SignOutConfirm
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainStoredTheme
import io.github.enricof64.eri.ui.theme.ThemeStorage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

private enum class Section { FILES, FOLDERS, DOWNLOADS, FILED }

/** The Mac app: connect (or try the demo), then a rail with the shared Files screens and the folders kept in step on this Mac. */
@Composable
fun MacApp(container: MacContainer, engine: SyncEngine, texts: MacTexts = MacTexts.forLocale()) {
    BrainStoredTheme(remember { macThemeStorage() }) {
      // the theme paints the window itself: without a surface the text colour of a dark theme sat on the system's white
      Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg, contentColor = BrainTheme.colors.t1) {
        var config by remember { mutableStateOf(container.config.load()) }
        var demo by remember { mutableStateOf(false) }
        // a saved files address rebuilds the environment (and so the screens), as on the phones
        var revision by remember { mutableStateOf(0) }
        val env = remember(config, demo, revision) {
            when {
                demo -> container.demoEnv()
                else -> config?.let { c -> container.envFor(c) { config = container.config.load(); revision++ } }
            }
        }
        // the folders are kept in step from the moment the app is open with a usable account, not only while the Folders page is shown;
        // a watcher that died is started again
        val blocked = demo || syncBlocker(config, texts, engine) != null
        LaunchedEffect(config, demo, blocked) {
            while (!blocked) {
                withContext(Dispatchers.IO) { engine.ensureRunning() }
                delay(15_000)
            }
        }
        Box(Modifier.fillMaxSize().padding(0.dp)) {
            when {
                env == null && config == null -> Connect(texts, onConnect = { container.config.save(it); config = it }, onDemo = { demo = true })
                env == null -> {
                    var askOut by remember { mutableStateOf(false) }
                    Message(if (config?.let { TransportPolicy.refusesAny(it.serverUrl, it.filesUrl) } == true) texts.plainHttpRefused else texts.notConfigured, texts.signOut) { askOut = true }
                    // nothing is dropped before the person has seen how many files are not uploaded yet
                    if (askOut) SignOutConfirm(remember { container.pendingUploads() }, { askOut = false; container.wipeLocal(); container.config.clear(); config = null }) { askOut = false }
                }
                else -> Shell(env, config, demo, texts, engine, remember(config, demo) { container.noticesFor(config, demo) }, onSignOut = { engine.stopAll(); container.wipeLocal(); container.config.clear(); config = null; demo = false })
            }
        }
      }
    }
}

/** The theme choice of this Mac (System / Light / Dark), kept in the user's preferences. */
private fun macThemeStorage(): ThemeStorage = object : ThemeStorage {
    private val prefs = java.util.prefs.Preferences.userRoot().node("io/github/enricof64/eri/files")
    override fun get(): String? = runCatching { prefs.get("theme_mode", null) }.getOrNull()
    override fun put(value: String) { runCatching { prefs.put("theme_mode", value) } }
}

@Composable
private fun Shell(env: FilesEnv, config: MacConfig?, demo: Boolean, texts: MacTexts, engine: SyncEngine, notices: FilingNoticeSource, onSignOut: () -> Unit) {
    var section by remember { mutableStateOf(Section.FILES) }
    var askSignOut by remember { mutableStateOf(false) }
    if (askSignOut && demo) AlertDialog(
        { askSignOut = false },
        text = { Text(texts.leaveDemoAsk) },
        confirmButton = { TextButton({ askSignOut = false; onSignOut() }) { Text(texts.leaveDemo) } },
        dismissButton = { TextButton({ askSignOut = false }) { Text(texts.cancel) } },
    )
    // with files still waiting to go up the person is told how many, and "Go back" / "Sign out anyway" say what each button does
    else if (askSignOut) SignOutConfirm(env.uploads?.jobs?.value?.count { it.active } ?: 0, { askSignOut = false; onSignOut() }) { askSignOut = false }
    Row(Modifier.fillMaxSize()) {
        NavigationRail {
            NavigationRailItem(section == Section.FILES, { section = Section.FILES }, { Icon(Icons.Default.Folder, null) }, label = { Text(texts.files) })
            NavigationRailItem(section == Section.FOLDERS, { section = Section.FOLDERS }, { Icon(Icons.Default.Sync, null) }, label = { Text(texts.folders) })
            NavigationRailItem(section == Section.DOWNLOADS, { section = Section.DOWNLOADS }, { Icon(Icons.Default.Download, null) }, label = { Text(texts.downloadsRail) })
            NavigationRailItem(section == Section.FILED, { section = Section.FILED }, { Icon(Icons.Default.Notifications, null) }, label = { Text(texts.filed) })
            NavigationRailItem(false, { askSignOut = true }, { Icon(Icons.Default.Logout, null) }, label = { Text(if (demo) texts.leaveDemo else texts.signOut) })
        }
        Box(Modifier.weight(1f).fillMaxSize()) {
            when (section) {
                Section.FILES -> FilesRoot(env)
                Section.FOLDERS -> SyncScreen(env, config, demo, texts, engine)
                Section.DOWNLOADS -> DownloadsScreen(env, engine, demo, texts)
                Section.FILED -> NoticesScreen(notices, texts)
            }
        }
    }
}

@Composable
private fun Connect(texts: MacTexts, onConnect: (MacConfig) -> Unit, onDemo: () -> Unit) {
    var server by remember { mutableStateOf("") }
    var files by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }
    var ca by remember { mutableStateOf("") }
    // the fields stay a readable width and centred: the limit comes first, so the window cannot stretch them
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
    Column(Modifier.widthIn(max = 480.dp).fillMaxWidth().padding(32.dp), verticalArrangement = Arrangement.Center) {
        Text(texts.title, style = MaterialTheme.typography.headlineMedium)
        Text(texts.subtitle, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 8.dp, bottom = 16.dp))
        OutlinedTextField(server, { server = it }, label = { Text(texts.serverAddress) }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(files, { files = it }, label = { Text(texts.filesAddress) }, singleLine = true, modifier = Modifier.fillMaxWidth().padding(top = 8.dp))
        OutlinedTextField(
            token, { token = it }, label = { Text(texts.token) }, singleLine = true, visualTransformation = PasswordVisualTransformation(),
            modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
        )
        OutlinedTextField(ca, { ca = it }, label = { Text(texts.caFile) }, singleLine = true, modifier = Modifier.fillMaxWidth().padding(top = 8.dp))
        val plain = TransportPolicy.refusesAny(server, files)
        if (plain) Text(texts.plainHttpRefused, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp))
        Row(Modifier.padding(top = 16.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Button(
                onClick = { onConnect(MacConfig(server.trim(), files.trim().ifEmpty { null }, token.trim(), ca.trim().ifEmpty { null })) },
                enabled = server.isNotBlank() && token.isNotBlank() && !plain,
            ) { Text(texts.connect) }
            // the window's own ink on its own paper (BrainTheme t1 on bg, AA in both themes), never the default tint
            OutlinedButton(onDemo, colors = ButtonDefaults.outlinedButtonColors(contentColor = BrainTheme.colors.t1)) { Text(texts.demo) }
        }
    }
    }
}

@Composable
private fun Message(text: String, action: String, onAction: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text(text, style = MaterialTheme.typography.bodyLarge)
        Button(onAction, Modifier.padding(top = 16.dp)) { Text(action) }
    }
}
