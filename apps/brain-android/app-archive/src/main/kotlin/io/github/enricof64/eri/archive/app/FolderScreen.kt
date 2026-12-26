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
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.TextButton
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

/** One folder of a volume: breadcrumb, sort and hidden switches, the list. Back goes one level up, then home. */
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
    var toTrash by remember { mutableStateOf<ArchiveEntry?>(null) }
    val trashFailed = stringResource(R.string.trash_move_failed)
    BackHandler { if (up != null) go(up) else home() }
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            if (path.isEmpty()) stringResource(R.string.place_phone) else BrowseRules.crumbs(path).joinToString(" / ") { it.first },
            style = MaterialTheme.typography.titleLarge,
        )
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton({ if (up != null) go(up) else home() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.folder_up)) }
            OutlinedButton({ sort = if (sort == SortBy.NAME) SortBy.DATE else SortBy.NAME }, Modifier.heightIn(min = BigTarget)) {
                Text(stringResource(if (sort == SortBy.NAME) R.string.sort_by_date else R.string.sort_by_name))
            }
            OutlinedButton({ hidden = !hidden }, Modifier.heightIn(min = BigTarget)) {
                Text(stringResource(if (hidden) R.string.hidden_hide else R.string.hidden_show))
            }
        }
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
                    LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        items(rows, key = { it.path }) { r -> EntryRow(r, { if (r.isFolder) go(r.path) }, { toTrash = r }) }
                    }
                }
            }
        }
    }
    toTrash?.let { e ->
        AlertDialog(
            onDismissRequest = { toTrash = null },
            text = { Text(stringResource(R.string.trash_move_confirm, e.name)) },
            confirmButton = {
                TextButton({
                    val file = root?.let { File(it, e.path) }
                    val ok = file != null && BrowseRules.isPlain(e.path) && app.trash.moveIn(file) != null
                    if (!ok) Toast.makeText(ctx, trashFailed, Toast.LENGTH_SHORT).show()
                    toTrash = null
                    listVersion++
                }) { Text(stringResource(R.string.trash_move)) }
            },
            dismissButton = { TextButton({ toTrash = null }) { Text(stringResource(R.string.trash_cancel)) } },
        )
    }
}

@Composable
private fun EntryRow(e: ArchiveEntry, onClick: () -> Unit, onTrash: () -> Unit) {
    val date = remember(e.modified) { if (e.modified > 0) DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(e.modified)) else "" }
    Column(
        Modifier.fillMaxWidth().heightIn(min = BigTarget).clickable(enabled = e.isFolder, onClick = onClick).padding(vertical = 8.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        // the kind is a word, not only an icon or a colour
        Text((if (e.isFolder) stringResource(R.string.kind_folder) + ": " else "") + e.name, style = MaterialTheme.typography.titleMedium)
        if (!e.isFolder) Text(listOf(StorageRules.size(e.size), date).filter { it.isNotEmpty() }.joinToString(" - "), style = MaterialTheme.typography.bodyMedium)
        if (!e.isFolder) TextButton(onTrash, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_move)) }
    }
}

private fun problemText(p: BrowseProblem): Int = when (p) {
    BrowseProblem.NOT_FOUND -> R.string.folder_not_found
    BrowseProblem.NOT_A_FOLDER -> R.string.folder_not_folder
    BrowseProblem.DENIED -> R.string.folder_denied
    BrowseProblem.OUTSIDE -> R.string.folder_not_found
    BrowseProblem.UNREACHABLE -> R.string.folder_unreachable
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
