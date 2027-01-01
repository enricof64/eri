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
import io.github.enricof64.eri.files.DownloadRow
import io.github.enricof64.eri.files.DownloadsMerge
import io.github.enricof64.eri.files.DownloadsRemote
import io.github.enricof64.eri.files.LocalDownload
import io.github.enricof64.eri.files.FilesBackend
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.NativeBackend
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.DateFormat
import java.util.Date

private fun localFiles(dir: File): List<LocalDownload> =
    dir.walkTopDown().onEnter { it.name != ".eri-sync" }.filter { it.isFile }.take(5000)
        .map { LocalDownload(it.relativeTo(dir).path.replace(File.separatorChar, '/'), it.length(), it.lastModified()) }.toList()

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
        val remote = if (base == null) null else io.github.enricof64.eri.files.runCatchingCancellable { NativeBackend(base, { token }, app.http).also { backend = it }.let { DownloadsRemote.read(it, f.space) } }.getOrNull()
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
                                else backend?.let { b -> io.github.enricof64.eri.files.runCatchingCancellable { fetch(b, folder!!.space, r, ctx.cacheDir) }.getOrNull() }
                                busyId = null
                                if (file == null) message = R.string.dl_fetch_failed else viewFile(ctx, file)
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
    // the revision is read first: every piece must be of it, and the whole must match its hash
    val item = b.item(space, r.serverId!!)
    val content = io.github.enricof64.eri.files.ContentCheck(item.hash)
    try {
        tmp.outputStream().use { out ->
            var offset = 0L
            while (true) {
                val chunk = b.readContentOf(space, item.id, item.etag, offset, 4L * 1024 * 1024)
                if (chunk.isEmpty()) break
                content.feed(chunk)
                out.write(chunk)
                offset += chunk.size
                if (offset >= r.size) break
            }
        }
        check(tmp.length() == r.size || r.size == 0L) { "short read" }
        content.verify()
    } catch (e: Throwable) { tmp.delete(); throw e }
    // an old copy must not be opened as if it were the new one when the rename fails
    target.delete()
    check(tmp.renameTo(target)) { "cannot finish the download" }
    target
}

/**
 * Hands [f] to a viewer, unless it is a program, a script or an Android package: the app never opens those (spec 1000.7), whatever the name says.
 * It tells the person once, in a sentence. Returns whether a viewer was started.
 */
internal fun viewFile(ctx: android.content.Context, f: File): Boolean {
    val head = runCatching { f.inputStream().use { ins -> val b = ByteArray(io.github.enricof64.eri.archive.ops.IncomingScan.HEAD); b.copyOf(maxOf(ins.read(b), 0)) } }.getOrDefault(ByteArray(0))
    if (!io.github.enricof64.eri.archive.ops.IncomingScan.mayOpen(f.name, head)) {
        android.widget.Toast.makeText(ctx, ctx.getString(R.string.scan_never_open), android.widget.Toast.LENGTH_LONG).show()
        return false
    }
    val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".files", f)
    val mime = MimeTypeMap.getSingleton().getMimeTypeFromExtension(f.extension.lowercase()) ?: "*/*"
    return runCatching {
        ctx.startActivity(Intent.createChooser(Intent(Intent.ACTION_VIEW).setDataAndType(uri, mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }.isSuccess
}
