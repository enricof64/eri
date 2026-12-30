// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.ops.ClipMode
import io.github.enricof64.eri.archive.ops.ClipSource
import io.github.enricof64.eri.archive.ops.LocalOps
import io.github.enricof64.eri.archive.ops.Paste
import io.github.enricof64.eri.archive.ops.PasteKind
import io.github.enricof64.eri.archive.ops.PastePlan
import io.github.enricof64.eri.archive.ops.PasteTarget
import io.github.enricof64.eri.archive.ops.UploadTree
import io.github.enricof64.eri.archive.remote.PlaceRecord
import io.github.enricof64.eri.archive.remote.RemoteFailure
import io.github.enricof64.eri.archive.remote.RemoteRules
import io.github.enricof64.eri.archive.remote.RemoteSource
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.DateFormat
import java.util.Date

/**
 * A file server of the house (WebDAV, SMB) as a place: the same folder list, sort and hidden switch as the other places, open (fetched to
 * the app's cache, then a viewer), save to the phone, upload, paste from the phone, new folder, rename and delete (spec 1000.2, 1000.6).
 * Nothing is ever replaced. Delete is final on the server and says so first.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun RemoteScreen(app: ArchiveContainer, placeId: String, path: String, go: (String) -> Unit, back: () -> Unit, remove: () -> Unit) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val record = remember(placeId) { app.places.get(placeId) }
    val source: RemoteSource? = remember(placeId) { record?.let(app::remoteSource) }
    if (record == null || source == null) {
        BackHandler(onBack = back)
        Column(Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.remote_gone), style = MaterialTheme.typography.bodyLarge)
            OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
        }
        return
    }
    var sort by rememberSaveable { mutableStateOf(SortBy.NAME) }
    var hidden by rememberSaveable { mutableStateOf(false) }
    var version by remember { mutableIntStateOf(0) }
    var listing by remember { mutableStateOf<Listing?>(null) }
    var note by remember { mutableStateOf<String?>(null) }
    var progress by remember { mutableStateOf<Pair<String, Float>?>(null) }
    var job by remember { mutableStateOf<Job?>(null) }
    var deleting by remember { mutableStateOf<ArchiveEntry?>(null) }
    var renaming by remember { mutableStateOf<ArchiveEntry?>(null) }
    var newFolder by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf<ArchiveEntry?>(null) }
    var confirmRemove by remember { mutableStateOf(false) }
    val clip by app.clipboard.collectAsStateWithLifecycle()
    val up = BrowseRules.parent(path)
    val failTexts = RemoteFailure.Kind.entries.associateWith { stringResource(remoteFailureRes(it)) }
    val textStopped = stringResource(R.string.erif_stopped)
    val textDone = stringResource(R.string.remote_done)
    val textOther = stringResource(R.string.erif_p_other)

    LaunchedEffect(source, path, version) {
        listing = null
        listing = source.list(path)
    }
    BackHandler { if (job != null) job?.cancel() else if (up != null) go(up) else back() }

    val names = (listing as? Listing.Ok)?.entries.orEmpty().map { it.name }
    fun run(label: String, block: suspend () -> String?) {
        if (job != null) return
        note = null
        job = scope.launch {
            try {
                note = block() ?: textDone
            } catch (e: CancellationException) {
                note = textStopped
            } catch (e: RemoteFailure) {
                note = failTexts.getValue(e.kind)
            } catch (e: java.io.IOException) {
                note = textOther
            } finally {
                progress = null; job = null; version++
            }
        }
    }

    fun open(e: ArchiveEntry) = run(e.name) {
        val dir = File(ctx.cacheDir, "server-downloads").apply { mkdirs() }
        val target = File(dir, RemoteRules.cacheName(placeId, e.path))
        val tmp = File(dir, target.name + ".part")
        try {
            withContext(Dispatchers.IO) { tmp.outputStream().use { source.download(e.path, e.size, it) { p -> progress = e.name to p } } }
            if (!tmp.renameTo(target)) throw java.io.IOException("rename")
        } catch (x: Throwable) { tmp.delete(); throw x }
        viewFile(ctx, target)
        null.also { note = null }
    }

    val createDoc = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        val e = saving
        saving = null
        if (uri != null && e != null) run(e.name) {
            var ok = false
            try {
                withContext(Dispatchers.IO) {
                    val out = ctx.contentResolver.openOutputStream(uri, "w") ?: throw java.io.IOException("no place to write")
                    out.use { source.download(e.path, e.size, it) { p -> progress = e.name to p } }
                }
                ok = true
            } finally {
                if (!ok) withContext(kotlinx.coroutines.NonCancellable + Dispatchers.IO) { runCatching { android.provider.DocumentsContract.deleteDocument(ctx.contentResolver, uri) } }
            }
            null
        }
    }

    fun describe(uri: Uri): Pair<String, Long>? = runCatching {
        ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { c ->
            if (!c.moveToFirst() || c.isNull(1)) null else (c.getString(0)?.takeIf { it.isNotBlank() } ?: return@use null) to c.getLong(1)
        }
    }.getOrNull()

    val pickFiles = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        if (uris.isNotEmpty()) run("upload") {
            val taken = ArrayList(names)
            var failed: RemoteFailure.Kind? = null
            var done = 0
            for (u in uris) {
                val (n, size) = describe(u) ?: continue
                val name = RemoteRules.uniqueAmong(n.substringAfterLast('/'), taken)
                if (LocalOps.checkName(name) != null) continue
                try {
                    withContext(Dispatchers.IO) {
                        val input = ctx.contentResolver.openInputStream(u) ?: throw java.io.IOException("gone")
                        input.use { source.upload(RemoteRules.child(path, name), size, it) { p -> progress = name to p } }
                    }
                    taken += name; done++
                } catch (f: RemoteFailure) { failed = failed ?: f.kind }
            }
            failed?.let { failTexts.getValue(it) }
        }
    }

    val plan = clip?.let { Paste.plan(it, PasteTarget.Remote) }
    fun pasteHere() {
        val c = clip ?: return
        val src = c.source as? ClipSource.Phone ?: return
        run("paste") {
            var failed: RemoteFailure.Kind? = null
            val root = File(src.root)
            val taken = ArrayList(names)
            withContext(Dispatchers.IO) {
                for (rel in src.paths) {
                    val f = File(root, rel)
                    if (LocalOps.isProtected(root, f) || !f.canonicalPath.startsWith(root.canonicalPath + File.separator)) continue
                    // the top item gets a free name; what is below it keeps its own
                    val top = RemoteRules.uniqueAmong(f.name, taken).also { taken += it }
                    val skip = HashSet<String>()
                    fun renamed(parent: String) = if (parent.isEmpty() || parent == f.name) top else top + parent.removePrefix(f.name)
                    for (step in UploadTree.steps(f)) {
                        try {
                            when (step) {
                                is UploadTree.Step.Mkdir -> {
                                    val parent = if (step.parent.isEmpty()) "" else renamed(step.parent)
                                    val name = if (step.parent.isEmpty()) top else step.name
                                    if (step.parent in skip) { skip += RemoteRules.child(step.parent, step.name); continue }
                                    source.mkdir(RemoteRules.child(RemoteRules.child(path, parent), name))
                                }
                                is UploadTree.Step.Put -> {
                                    if (step.parent in skip) continue
                                    val parent = if (step.parent.isEmpty()) "" else renamed(step.parent)
                                    val name = if (step.parent.isEmpty()) top else step.file.name
                                    step.file.inputStream().use { source.upload(RemoteRules.child(RemoteRules.child(path, parent), name), step.file.length(), it) { p -> progress = name to p } }
                                }
                            }
                        } catch (x: RemoteFailure) { failed = failed ?: x.kind; if (step is UploadTree.Step.Mkdir) skip += RemoteRules.child(step.parent, step.name) }
                    }
                }
            }
            failed?.let { failTexts.getValue(it) }
        }
    }

    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            record.name + if (path.isEmpty()) "" else " / " + BrowseRules.crumbs(path).joinToString(" / ") { it.first },
            style = MaterialTheme.typography.titleLarge,
            modifier = Modifier.semantics { heading() },
        )
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton({ if (up != null) go(up) else back() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(if (up != null) R.string.folder_up else R.string.connect_back)) }
            OutlinedButton({ sort = if (sort == SortBy.NAME) SortBy.DATE else SortBy.NAME }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(if (sort == SortBy.NAME) R.string.sort_by_date else R.string.sort_by_name)) }
            OutlinedButton({ hidden = !hidden }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(if (hidden) R.string.hidden_hide else R.string.hidden_show)) }
            Button({ pickFiles.launch(arrayOf("*/*")) }, Modifier.heightIn(min = BigTarget), enabled = job == null) { Text(stringResource(R.string.erif_upload)) }
            OutlinedButton({ newFolder = true }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_new_folder)) }
            if (path.isEmpty()) OutlinedButton({ confirmRemove = true }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.remote_forget)) }
        }
        note?.let { Text(it, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary) }
        progress?.let { (n, p) ->
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(stringResource(R.string.remote_working, n), style = MaterialTheme.typography.bodyLarge)
                LinearProgressIndicator(progress = { p }, modifier = Modifier.fillMaxWidth())
                OutlinedButton({ job?.cancel() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_stop)) }
            }
        }
        clip?.let { c -> PasteBar(c.count, c.mode == ClipMode.MOVE, plan ?: PastePlan(PasteKind.NOT_SUPPORTED), ::pasteHere) { app.clipboard.value = null } }
        when (val l = listing) {
            null -> Text(stringResource(R.string.erif_loading), style = MaterialTheme.typography.bodyLarge)
            is Listing.Failed -> Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(remoteProblemRes(l.problem)), style = MaterialTheme.typography.bodyLarge)
                OutlinedButton({ version++ }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_retry)) }
            }
            is Listing.Ok -> {
                val rows = remember(l, sort, hidden) { BrowseRules.arrange(l.entries, sort, hidden) }
                if (rows.isEmpty()) Text(stringResource(R.string.folder_empty), style = MaterialTheme.typography.bodyLarge)
                else LazyColumn(Modifier.fillMaxWidth().weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    items(rows, key = { it.path }) { r ->
                        RemoteRow(r, { if (r.isFolder) go(r.path) else open(r) }, open = { open(r) }, save = { saving = r; createDoc.launch(r.name) }, rename = { renaming = r }, delete = { deleting = r })
                    }
                }
            }
        }
    }
    deleting?.let { e ->
        DeleteDialog(listOf(e.name), kind = DeleteKind.SERVER_FINAL, ok = {
            deleting = null
            run(e.name) { try { source.delete(e.path); null } catch (f: RemoteFailure) { failTexts.getValue(f.kind) } }
        }, cancel = { deleting = null })
    }
    renaming?.let { e ->
        NameDialog(R.string.ops_rename, e.name, ok = { n ->
            renaming = null
            val why = LocalOps.checkName(n)
            if (why != null) { note = failTexts.getValue(RemoteFailure.Kind.OTHER); return@NameDialog }
            run(e.name) { try { source.rename(e.path, RemoteRules.child(BrowseRules.parent(e.path).orEmpty(), n)); null } catch (f: RemoteFailure) { failTexts.getValue(f.kind) } }
        }, cancel = { renaming = null })
    }
    if (newFolder) NameDialog(R.string.ops_new_folder, "", ok = { n ->
        newFolder = false
        if (LocalOps.checkName(n) != null) { note = failTexts.getValue(RemoteFailure.Kind.OTHER); return@NameDialog }
        run(n) { try { source.mkdir(RemoteRules.child(path, n)); null } catch (f: RemoteFailure) { failTexts.getValue(f.kind) } }
    }, cancel = { newFolder = false })
    if (confirmRemove) androidx.compose.material3.AlertDialog(
        onDismissRequest = { confirmRemove = false },
        text = { Text(stringResource(R.string.remote_forget_confirm, record.name)) },
        confirmButton = { TextButton({ confirmRemove = false; app.places.remove(placeId); remove() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.remote_forget)) } },
        dismissButton = { TextButton({ confirmRemove = false }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_cancel)) } },
    )
}

private fun remoteProblemRes(p: BrowseProblem): Int = when (p) {
    BrowseProblem.AUTH -> R.string.folder_auth
    BrowseProblem.DENIED -> R.string.folder_denied
    BrowseProblem.NOT_FOUND, BrowseProblem.OUTSIDE -> R.string.folder_not_found
    BrowseProblem.NOT_A_FOLDER -> R.string.folder_not_folder
    BrowseProblem.UNREACHABLE -> R.string.folder_unreachable
}

@Composable
private fun RemoteRow(e: ArchiveEntry, onClick: () -> Unit, open: () -> Unit, save: () -> Unit, rename: () -> Unit, delete: () -> Unit) {
    val date = remember(e.modified) { if (e.modified > 0) DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(e.modified)) else "" }
    var menu by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth().heightIn(min = BigTarget).clickable(role = androidx.compose.ui.semantics.Role.Button, onClick = onClick).padding(vertical = 8.dp), verticalArrangement = Arrangement.Center) {
        Text((if (e.isFolder) stringResource(R.string.kind_folder) + ": " else "") + e.name, style = MaterialTheme.typography.titleMedium)
        if (!e.isFolder) Text(listOf(StorageRules.size(e.size), date).filter { it.isNotEmpty() }.joinToString(" - "), style = MaterialTheme.typography.bodyMedium)
        TextButton({ menu = true }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_more)) }
        DropdownMenu(menu, { menu = false }) {
            @Composable fun item(label: Int, f: () -> Unit) = DropdownMenuItem({ Text(stringResource(label)) }, { menu = false; f() }, Modifier.heightIn(min = BigTarget))
            if (!e.isFolder) { item(R.string.ops_open_with, open); item(R.string.erif_save, save) }
            item(R.string.ops_rename, rename)
            item(R.string.ops_delete, delete)
        }
    }
}
