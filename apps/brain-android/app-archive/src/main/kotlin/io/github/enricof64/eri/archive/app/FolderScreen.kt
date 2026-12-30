// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.ops.Clip
import io.github.enricof64.eri.archive.ops.ClipMode
import io.github.enricof64.eri.archive.ops.ClipSource
import io.github.enricof64.eri.archive.ops.LocalOps
import io.github.enricof64.eri.archive.ops.Paste
import io.github.enricof64.eri.archive.ops.PasteKind
import io.github.enricof64.eri.archive.ops.PastePlan
import io.github.enricof64.eri.archive.ops.PasteTarget
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import android.widget.Toast
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.repeatOnLifecycle
import io.github.enricof64.eri.archive.R
import java.io.File
import java.text.DateFormat
import java.util.Date

/**
 * One folder of a volume (spec 1000.2, screen 3): breadcrumb, sort and hidden switches, the list; select mode with a bar (Copy, Move,
 * Share, Delete, Rename); the clipboard that works across places; a «More» menu on every row so nothing hides behind a long press.
 * Back goes one level up, then home. Delete is the app's trash. Other apps' folders are shown as protected, with no action.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun FolderScreen(app: ArchiveContainer, rootId: String, path: String, go: (String) -> Unit, home: () -> Unit) {
    val root = remember(rootId) { app.roots.roots().firstOrNull { it.id == rootId }?.path?.let(::File) }
    var sort by rememberSaveable { mutableStateOf(SortBy.NAME) }
    var hidden by rememberSaveable { mutableStateOf(false) }
    val source = remember(root) { root?.let(::LocalSource) }
    var listVersion by remember { mutableIntStateOf(0) }
    val listing = remember(source, path, listVersion) { source?.list(path) ?: Listing.Failed(BrowseProblem.NOT_FOUND) }
    val up = BrowseRules.parent(path)
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val clip by app.clipboard.collectAsStateWithLifecycle()
    var selecting by rememberSaveable { mutableStateOf(false) }
    var selected by remember { mutableStateOf(setOf<String>()) }
    var toTrash by remember { mutableStateOf<List<ArchiveEntry>?>(null) }
    var renaming by remember { mutableStateOf<ArchiveEntry?>(null) }
    var newFolder by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf<OpSummary?>(null) }
    var message by remember { mutableStateOf<Int?>(null) }
    var working by remember { mutableStateOf<Pair<String, Float>?>(null) }
    val trashFailed = stringResource(R.string.trash_move_failed)
    val dirNow = remember(root, path) { root?.let { if (path.isEmpty()) it else File(it, path) } }
    BackHandler { if (selecting) { selecting = false; selected = emptySet() } else if (up != null) go(up) else home() }

    val entries = (listing as? Listing.Ok)?.entries.orEmpty()
    fun fileOf(e: ArchiveEntry): File? = root?.let { File(it, e.path) }
    fun isProtected(e: ArchiveEntry) = root != null && LocalOps.isProtected(root, File(root, e.path))
    fun clipOf(mode: ClipMode, es: List<ArchiveEntry>) {
        val r = root ?: return
        app.clipboard.value = Clip(mode, ClipSource.Phone(r.path, es.map { it.path }))
        selecting = false; selected = emptySet(); note = null; message = null
    }
    fun trash(es: List<ArchiveEntry>) {
        var failed = 0
        scope.launch {
            withContext(Dispatchers.IO) { es.forEach { e -> val f = fileOf(e); if (f == null || !BrowseRules.isPlain(e.path) || isProtected(e) || app.trash.moveIn(f) == null) failed++ } }
            note = OpSummary(es.size - failed, failed, if (failed > 0) LocalOps.Why.DENIED else null)
            if (failed > 0) Toast.makeText(ctx, trashFailed, Toast.LENGTH_SHORT).show()
            toTrash = null; selecting = false; selected = emptySet(); listVersion++
        }
    }
    val target = remember(root) { root?.let { PasteTarget.Phone(it.path) } }
    val plan = clip?.let { c -> target?.let { Paste.plan(c, it) } }
    fun pasteHere() {
        val c = clip ?: return
        val dest = dirNow ?: return
        val p = plan ?: return
        scope.launch {
            when (val src = c.source) {
                is ClipSource.Phone -> if (p.kind == PasteKind.LOCAL_COPY || p.kind == PasteKind.LOCAL_MOVE) {
                    note = PasteRunner.local(src, c.mode, dest)
                    // a move leaves nothing to paste twice; a copy can be pasted again somewhere else
                    if (c.mode == ClipMode.MOVE) app.clipboard.value = null
                }
                is ClipSource.Erif -> {
                    val session = profiles.active?.let(app::erifSession)
                    if (p.kind == PasteKind.DOWNLOAD && session != null) {
                        note = PasteRunner.download(session, src, dest, { n, pr -> working = n to pr }, p.originalsStay)
                        working = null
                    }
                }
            }
            listVersion++
        }
    }
    val shareable = entries.filter { it.path in selected && !it.isFolder && !isProtected(it) }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            if (path.isEmpty()) stringResource(R.string.place_phone) else BrowseRules.crumbs(path).joinToString(" / ") { it.first },
            style = MaterialTheme.typography.titleLarge,
            modifier = Modifier.semantics { heading() },
        )
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton({ if (up != null) go(up) else home() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.folder_up)) }
            OutlinedButton({ sort = if (sort == SortBy.NAME) SortBy.DATE else SortBy.NAME }, Modifier.heightIn(min = BigTarget)) {
                Text(stringResource(if (sort == SortBy.NAME) R.string.sort_by_date else R.string.sort_by_name))
            }
            OutlinedButton({ hidden = !hidden }, Modifier.heightIn(min = BigTarget)) {
                Text(stringResource(if (hidden) R.string.hidden_hide else R.string.hidden_show))
            }
            if (!selecting) {
                OutlinedButton({ selecting = true; selected = emptySet() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_select)) }
                OutlinedButton({ newFolder = true }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_new_folder)) }
            }
        }
        note?.let { Text(summaryText(it), style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary) }
        message?.let { Text(stringResource(it), style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary) }
        working?.let { (n, pr) -> Column { Text(stringResource(R.string.erif_saving, n)); LinearProgressIndicator(progress = { pr }, modifier = Modifier.fillMaxWidth()) } }
        clip?.let { c -> PasteBar(c.count, c.mode == ClipMode.MOVE, plan ?: PastePlan(PasteKind.NOT_SUPPORTED), ::pasteHere) { app.clipboard.value = null } }
        if (selecting) SelectBar(
            selected.size,
            onCopy = { clipOf(ClipMode.COPY, entries.filter { it.path in selected }) },
            onMove = { clipOf(ClipMode.MOVE, entries.filter { it.path in selected }) },
            onShare = if (shareable.isNotEmpty() && shareable.size == selected.size) ({ shareFiles(ctx, shareable.mapNotNull(::fileOf)) }) else null,
            onDelete = { toTrash = entries.filter { it.path in selected } },
            onRename = if (selected.size == 1) ({ renaming = entries.firstOrNull { it.path in selected } }) else null,
            onAll = { selected = entries.filter { hidden || !it.hidden }.filterNot(::isProtected).map { it.path }.toSet() },
            onCancel = { selecting = false; selected = emptySet() },
        )
        when (listing) {
            is Listing.Failed -> Text(stringResource(problemText(listing.problem)), style = MaterialTheme.typography.bodyLarge)
            is Listing.Ok -> {
                val rows = remember(listing, sort, hidden, path) {
                    val arranged = BrowseRules.arrange(listing.entries, sort, hidden)
                    if (path.isEmpty() && source != null) {
                        // the well-known folders first, then the rest (spec 1000.2, screen 2)
                        val known = source.knownFolders()
                        arranged.sortedBy { e -> known.indexOf(e.name).let { if (it < 0) Int.MAX_VALUE else it } }
                    } else arranged
                }
                if (rows.isEmpty()) {
                    Text(stringResource(R.string.folder_empty), style = MaterialTheme.typography.bodyLarge)
                } else {
                    LazyColumn(Modifier.fillMaxWidth().weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        items(rows, key = { it.path }) { r ->
                            val prot = isProtected(r)
                            EntryRow(
                                r, prot, selecting, r.path in selected,
                                onClick = {
                                    when {
                                        prot -> Unit
                                        selecting -> selected = if (r.path in selected) selected - r.path else selected + r.path
                                        r.isFolder -> go(r.path)
                                        else -> fileOf(r)?.let { viewFile(ctx, it) }
                                    }
                                },
                                actions = RowActions(
                                    open = if (!r.isFolder) ({ fileOf(r)?.let { viewFile(ctx, it) } }) else null,
                                    share = if (!r.isFolder) ({ fileOf(r)?.let { shareFiles(ctx, listOf(it)) } }) else null,
                                    copy = { clipOf(ClipMode.COPY, listOf(r)) },
                                    move = { clipOf(ClipMode.MOVE, listOf(r)) },
                                    rename = { renaming = r },
                                    delete = { toTrash = listOf(r) },
                                ),
                            )
                        }
                    }
                }
            }
        }
    }
    toTrash?.let { es -> DeleteDialog(es.map { it.name }, kind = DeleteKind.PHONE, ok = { trash(es) }, cancel = { toTrash = null }) }
    renaming?.let { e ->
        NameDialog(R.string.ops_rename, e.name, ok = { n ->
            val f = fileOf(e)
            val r = if (f == null || isProtected(e)) LocalOps.Result.Failed(LocalOps.Why.PROTECTED) else LocalOps.rename(f, n)
            note = if (r is LocalOps.Result.Done) OpSummary(1, 0) else OpSummary(0, 1, (r as LocalOps.Result.Failed).why)
            renaming = null; selecting = false; selected = emptySet(); listVersion++
        }, cancel = { renaming = null })
    }
    if (newFolder) NameDialog(R.string.ops_new_folder, "", ok = { n ->
        val d = dirNow
        val r = if (d == null || (root != null && LocalOps.isProtected(root, d))) LocalOps.Result.Failed(LocalOps.Why.PROTECTED) else LocalOps.newFolder(d, n)
        note = if (r is LocalOps.Result.Done) OpSummary(1, 0) else OpSummary(0, 1, (r as LocalOps.Result.Failed).why)
        newFolder = false; listVersion++
    }, cancel = { newFolder = false })
}

internal class RowActions(
    val open: (() -> Unit)?, val share: (() -> Unit)?, val copy: () -> Unit, val move: () -> Unit, val rename: () -> Unit, val delete: () -> Unit,
)

@Composable
private fun EntryRow(e: ArchiveEntry, protected: Boolean, selecting: Boolean, picked: Boolean, onClick: () -> Unit, actions: RowActions) {
    val date = remember(e.modified) { if (e.modified > 0) DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(e.modified)) else "" }
    var menu by remember { mutableStateOf(false) }
    Column(
        Modifier.fillMaxWidth().heightIn(min = BigTarget).clickable(enabled = !protected, role = androidx.compose.ui.semantics.Role.Button, onClick = onClick).padding(vertical = 8.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        // the kind and the selection are words, not only an icon or a colour
        val mark = if (selecting && !protected) stringResource(if (picked) R.string.ops_marked else R.string.ops_not_marked) + " " else ""
        Text(mark + (if (e.isFolder) stringResource(R.string.kind_folder) + ": " else "") + e.name, style = MaterialTheme.typography.titleMedium)
        if (protected) Text(stringResource(R.string.ops_protected), style = MaterialTheme.typography.bodyMedium)
        else if (!e.isFolder) Text(listOf(StorageRules.size(e.size), date).filter { it.isNotEmpty() }.joinToString(" - "), style = MaterialTheme.typography.bodyMedium)
        if (!protected && !selecting) {
            TextButton({ menu = true }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_more)) }
            DropdownMenu(menu, { menu = false }) {
                @Composable fun item(label: Int, f: () -> Unit) = DropdownMenuItem({ Text(stringResource(label)) }, { menu = false; f() }, Modifier.heightIn(min = BigTarget))
                actions.open?.let { item(R.string.ops_open_with, it) }
                actions.share?.let { item(R.string.ops_share, it) }
                item(R.string.ops_copy, actions.copy)
                item(R.string.ops_move, actions.move)
                item(R.string.ops_rename, actions.rename)
                item(R.string.ops_delete, actions.delete)
            }
        }
    }
}

private fun problemText(p: BrowseProblem): Int = when (p) {
    BrowseProblem.NOT_FOUND -> R.string.folder_not_found
    BrowseProblem.NOT_A_FOLDER -> R.string.folder_not_folder
    BrowseProblem.DENIED -> R.string.folder_denied
    BrowseProblem.OUTSIDE -> R.string.folder_not_found
    BrowseProblem.UNREACHABLE -> R.string.folder_unreachable
    BrowseProblem.AUTH -> R.string.folder_auth
}

/** Before the system page for all-files access: what it is for, what the app will not do, one button (spec 1000.2, screen 10). */
@Composable
internal fun PermissionExplainer(back: () -> Unit, granted: () -> Unit) {
    val ctx = LocalContext.current
    val owner = LocalLifecycleOwner.current
    // back from the system page: if the person turned it on, go straight to the folder
    LaunchedEffect(owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            if (android.os.Environment.isExternalStorageManager()) granted()
        }
    }
    BackHandler(onBack = back)
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.explain_title), style = MaterialTheme.typography.headlineSmall)
        Text(stringResource(R.string.explain_for), style = MaterialTheme.typography.bodyLarge)
        Text(stringResource(R.string.explain_never), style = MaterialTheme.typography.bodyLarge)
        Button(
            onClick = {
                val own = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:" + ctx.packageName))
                runCatching { ctx.startActivity(own) }.onFailure { runCatching { ctx.startActivity(Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION)) } }
            },
            modifier = Modifier.fillMaxWidth().heightIn(min = BigTarget),
        ) { Text(stringResource(R.string.explain_open)) }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}
