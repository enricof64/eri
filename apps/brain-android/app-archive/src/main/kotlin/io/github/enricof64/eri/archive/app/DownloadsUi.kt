// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.content.Intent
import android.webkit.MimeTypeMap
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.sync.DownloadRow
import io.github.enricof64.eri.archive.sync.DownloadsArea
import io.github.enricof64.eri.archive.sync.DownloadsMerge
import io.github.enricof64.eri.archive.sync.LocalFile
import io.github.enricof64.eri.archive.sync.RemoteFile
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.NativeBackend
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.DateFormat
import java.util.Date

/** What the server holds under `Downloads/<device>/`, one level of subfolders deep at most 4 (a cap, so a huge tree cannot run away). */
private suspend fun remoteFiles(b: FilesBackend, space: String): List<RemoteFile> {
    val out = ArrayList<RemoteFile>()
    val root = b.listFolder(space, null).items.firstOrNull { it.isDir && it.name == DownloadsArea.ROOT } ?: return out
    for (dev in b.listFolder(space, root.id).items.filter { it.isDir }) {
        suspend fun walk(id: String, prefix: String, depth: Int) {
            var after: String? = null
            do {
                val page = b.listFolder(space, id, after)
                for (it in page.items) {
                    if (it.isDir) { if (depth < 4) walk(it.id, prefix + it.name + "/", depth + 1) }
                    else if (out.size < 5000) out += RemoteFile(dev.name, it.id, prefix + it.name, it.size, it.mtime)
                }
                after = page.next
            } while (after != null)
        }
        walk(dev.id, "", 0)
    }
    return out
}

private fun localFiles(dir: File): List<LocalFile> =
    dir.walkTopDown().onEnter { it.name != ".eri-sync" }.filter { it.isFile }.take(5000)
        .map { LocalFile(it.relativeTo(dir).path.replace(File.separatorChar, '/'), it.length(), it.lastModified()) }.toList()

/** The Downloads of all this person's devices as ONE list. This phone's files are on the phone; the others' are «on the server» until tapped. */
@Composable
internal fun DownloadsScreen(app: ArchiveContainer, back: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val folder = remember { app.sync.folder() }
    var rows by remember { mutableStateOf<List<DownloadRow>?>(null) }
    var message by remember { mutableStateOf<Int?>(null) }
    var showHidden by remember { mutableStateOf(false) }
    var busyId by remember { mutableStateOf<String?>(null) }
    var backend by remember { mutableStateOf<FilesBackend?>(null) }
    BackHandler(onBack = back)
    LaunchedEffect(folder, showHidden) {
        val f = folder ?: return@LaunchedEffect
        val local = withContext(Dispatchers.IO) { localFiles(File(f.dir)) }
        val profile = app.profiles.state.value.profiles.firstOrNull { it.id == f.profileId }
        val base = profile?.let { FilesEndpoint.resolve(it) }
        val token = profile?.let { app.profiles.token(it.id) }.orEmpty()
        val remote = if (base == null) null else runCatching { NativeBackend(base, { token }, app.http).also { backend = it }.let { remoteFiles(it, f.space) } }.getOrNull()
        if (remote == null) message = R.string.dl_server_unreachable
        rows = DownloadsMerge.merge(f.label, local, remote.orEmpty(), showHidden)
    }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(stringResource(R.string.dl_title), style = MaterialTheme.typography.headlineSmall)
        Text(stringResource(R.string.dl_intro), style = MaterialTheme.typography.bodyMedium)
        message?.let { Text(stringResource(it), style = MaterialTheme.typography.bodyLarge) }
        OutlinedButton({ showHidden = !showHidden }, Modifier.heightIn(min = BigTarget)) {
            Text(stringResource(if (showHidden) R.string.hidden_hide else R.string.hidden_show))
        }
        when {
            folder == null -> Text(stringResource(R.string.dl_not_set_up), style = MaterialTheme.typography.bodyLarge)
            rows == null -> Text(stringResource(R.string.sync_loading))
            rows.orEmpty().isEmpty() -> Text(stringResource(R.string.dl_empty), style = MaterialTheme.typography.bodyLarge)
            else -> LazyColumn(Modifier.fillMaxWidth().weightFill(), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                items(rows.orEmpty(), key = { it.badge + "/" + it.path }) { r ->
                    val date = remember(r.modified) { if (r.modified > 0) DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(r.modified * 1000)) else "" }
                    Column(
                        Modifier.fillMaxWidth().heightIn(min = BigTarget).clickable {
                            scope.launch {
                                busyId = r.serverId ?: r.path
                                message = null
                                val file = if (r.serverId == null) File(folder!!.dir, r.path)
                                else backend?.let { b -> runCatching { fetch(b, folder!!.space, r, ctx.cacheDir) }.getOrNull() }
                                busyId = null
                                if (file == null) message = R.string.dl_fetch_failed else open(ctx, file)
                            }
                        }.padding(vertical = 6.dp),
                    ) {
                        // the badge and «on the server» are words, not only colours or icons
                        Text(r.name, style = MaterialTheme.typography.titleMedium)
                        Text(
                            listOf(r.badge, if (r.onServerOnly) stringResource(R.string.dl_on_server) else "", StorageRules.size(r.size), date).filter { it.isNotEmpty() }.joinToString(" - "),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        if (busyId == (r.serverId ?: r.path)) Text(stringResource(R.string.dl_fetching), style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}

private fun Modifier.weightFill(): Modifier = this.heightIn(max = 4000.dp)

/** Fetch to the app's cache (never into Download: that folder is sent to the server, and a fetched copy must not go back up). */
private suspend fun fetch(b: FilesBackend, space: String, r: DownloadRow, cache: File): File = withContext(Dispatchers.IO) {
    val dir = File(cache, "server-downloads").apply { mkdirs() }
    val target = File(dir, r.badge.filter { it.isLetterOrDigit() } + "-" + r.name.replace(Regex("[^A-Za-z0-9._ -]"), "_"))
    val tmp = File(dir, target.name + ".part")
    tmp.outputStream().use { out ->
        var offset = 0L
        while (true) {
            val chunk = b.readContent(space, r.serverId!!, offset, 4L * 1024 * 1024)
            if (chunk.isEmpty()) break
            out.write(chunk)
            offset += chunk.size
            if (offset >= r.size) break
        }
    }
    check(tmp.length() == r.size || r.size == 0L) { "short read" }
    tmp.renameTo(target)
    target
}

private fun open(ctx: android.content.Context, f: File) {
    val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f)
    val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(f.extension.lowercase()) ?: "*/*"
    runCatching {
        ctx.startActivity(Intent.createChooser(Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}
