// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.DeviceLabel
import io.github.enricof64.eri.files.DownloadRow
import io.github.enricof64.eri.files.DownloadsMerge
import io.github.enricof64.eri.files.DownloadsRemote
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.LocalDownload
import io.github.enricof64.eri.filesui.FilesEnv
import java.io.File
import java.text.DateFormat
import java.util.Date
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** The words of the Downloads screen. */
class DownloadsTexts(
    val title: String, val intro: String, val notSetUp: String, val empty: String, val unreachable: String, val onServer: String,
    val showHidden: String, val hideHidden: String, val openFolder: String, val fetching: String, val fetchFailed: String, val thisDevice: String,
)

/** What the screen shows: this Mac's downloads and the server's, as one list grouped by device. No Compose in here, so a test can run it. */
class DownloadsModel(private val backend: FilesBackend, private val folder: SyncFolder) {
    /** The badge of this Mac: the last segment of the server folder (`Da sistemare/Downloads/Mac`). */
    val ownLabel: String = folder.folderPath?.substringAfterLast('/')?.takeIf { it.isNotBlank() }?.let { DeviceLabel.clean(it, DeviceLabel.MAC) } ?: DeviceLabel.MAC

    class Loaded(val groups: List<Pair<String, List<DownloadRow>>>, val serverReached: Boolean)

    /** A server that cannot be reached still shows this Mac's own files. */
    suspend fun load(showHidden: Boolean): Loaded {
        val local = withContext(Dispatchers.IO) { localFiles(File(folder.dir)) }
        val remote = runCatching { DownloadsRemote.read(backend, folder.space) }
        val rows = DownloadsMerge.merge(ownLabel, local, remote.getOrDefault(emptyList()), showHidden)
        return Loaded(DownloadsMerge.grouped(ownLabel, rows), remote.isSuccess)
    }

    /** The server item of a row that is only there, for the fetch. */
    suspend fun item(row: DownloadRow) = backend.item(folder.space, row.serverId!!)

    companion object {
        const val MAX_LOCAL = 5000

        /** Files of [dir], all levels, never the engine's own `.eri-sync`; a cap so a huge folder cannot stall the screen. */
        fun localFiles(dir: File): List<LocalDownload> =
            dir.walkTopDown().onEnter { it.name != ".eri-sync" }.filter { it.isFile }.take(MAX_LOCAL)
                .map { LocalDownload(it.relativeTo(dir).path.replace(File.separatorChar, '/'), it.length(), it.lastModified()) }.toList()
    }
}

/**
 * "Downloads": the downloads of all this person's devices as ONE list, grouped by device (the badge is the server folder's name).
 * This Mac's files are here already; the others' say "on the server" and are fetched into the app's own cache when clicked, never
 * into the Downloads folder (a fetched copy there would be uploaded again under this Mac's name).
 */
@Composable
fun DownloadsScreen(env: FilesEnv, engine: SyncEngine, demo: Boolean, texts: MacTexts) {
    val t = texts.downloads
    val folder = remember(demo) { if (demo) null else engine.folders().firstOrNull { it.preset == Preset.DOWNLOADS.key } }
    var loaded by remember { mutableStateOf<DownloadsModel.Loaded?>(null) }
    var showHidden by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val model = remember(folder) { folder?.let { DownloadsModel(env.backend, it) } }
    LaunchedEffect(model, showHidden) { if (model != null) loaded = model.load(showHidden) }
    Column(Modifier.fillMaxSize().padding(24.dp)) {
        Text(t.title, style = MaterialTheme.typography.headlineSmall)
        Text(t.intro, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(vertical = 8.dp))
        when {
            model == null -> Text(t.notSetUp, style = MaterialTheme.typography.bodyMedium)
            else -> {
                androidx.compose.foundation.layout.Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton({ showHidden = !showHidden }) { Text(if (showHidden) t.hideHidden else t.showHidden) }
                    OutlinedButton({ runCatching { java.awt.Desktop.getDesktop().open(File(folder!!.dir)) } }) { Text(t.openFolder) }
                }
                val l = loaded
                if (l != null && !l.serverReached) Text(t.unreachable, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp))
                message?.let { Text(it, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = 8.dp)) }
                when {
                    l == null -> Unit
                    l.groups.isEmpty() -> Text(t.empty, Modifier.padding(top = 16.dp), style = MaterialTheme.typography.bodyMedium)
                    else -> LazyColumn(Modifier.padding(top = 12.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        l.groups.forEach { (badge, rows) ->
                            item(key = "h-$badge") {
                                Text(if (badge == model.ownLabel) "$badge - ${t.thisDevice}" else badge, style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 12.dp, bottom = 4.dp))
                            }
                            items(rows.size, key = { i -> "$badge/${rows[i].path}/${rows[i].serverId}" }) { i ->
                                val r = rows[i]
                                val date = if (r.modified > 0) DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(r.modified * 1000)) else ""
                                Column(Modifier.fillMaxWidth().clickable {
                                    scope.launch {
                                        busy = r.path; message = null
                                        runCatching {
                                            if (r.serverId == null) env.local.openWith(File(folder!!.dir, r.path).path, r.name)
                                            else {
                                                val item = model.item(r)
                                                val handle = env.local.fetch(env.backend, folder!!.space, item) { }
                                                env.local.openWith(handle, r.name)
                                            }
                                        }.onFailure { message = t.fetchFailed }
                                        busy = null
                                    }
                                }.padding(vertical = 6.dp)) {
                                    Text(r.name, style = MaterialTheme.typography.bodyLarge)
                                    Text(
                                        listOf(if (r.onServerOnly) t.onServer else "", humanSize(r.size), date, if (r.path.contains('/')) r.path.substringBeforeLast('/') else "").filter { it.isNotEmpty() }.joinToString(" - "),
                                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                    if (busy == r.path) Text(t.fetching, style = MaterialTheme.typography.labelSmall)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

private fun humanSize(b: Long): String = when {
    b < 1024 -> "$b B"
    b < 1024 * 1024 -> "${b / 1024} KB"
    b < 1024L * 1024 * 1024 -> "%.1f MB".format(b / 1048576.0)
    else -> "%.1f GB".format(b / 1073741824.0)
}
