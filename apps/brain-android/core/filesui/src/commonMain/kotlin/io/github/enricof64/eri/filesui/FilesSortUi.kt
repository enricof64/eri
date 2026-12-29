// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Box
import androidx.compose.material.icons.filled.DocumentScanner
import androidx.compose.material.icons.filled.Scanner
import androidx.compose.material.icons.filled.UploadFile
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Inbox
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Badge
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FolderPicker
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SortController
import io.github.enricof64.eri.files.SortStatus
import io.github.enricof64.eri.files.SortSuggestion
import io.github.enricof64.eri.files.SortTarget
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * The "To sort" row of the Spaces screen, with the number of files waiting. Drawn only when the server has the feature
 * (`GET /v1/files/sort` is a 404 otherwise, and on any failure nothing is drawn).
 */
@Composable
internal fun SortEntry(env: FilesEnv, reload: Int, onOpen: () -> Unit) {
    val status by produceState<SortStatus?>(null, env, reload) { value = runCatching { env.backend.sortStatus() }.getOrNull() }
    val st = status?.takeIf { it.enabled } ?: return
    ListItem(
        headlineContent = { Text(stringResource(Res.string.sort_title)) },
        supportingContent = { Text(if (st.count > 0) stringResource(Res.string.sort_entry_waiting, st.count) else stringResource(Res.string.sort_entry_empty)) },
        leadingContent = { Icon(Icons.Default.Inbox, null) },
        trailingContent = if (st.count > 0) ({ Badge { Text(st.count.toString()) } }) else null,
        modifier = Modifier.clickable(onClick = onOpen),
    )
}

@Composable
private fun reasonText(s: SortSuggestion): String = when (s.reasonCode) {
    "rule" -> stringResource(Res.string.sort_reason_rule)
    "learned_correspondent" -> stringResource(Res.string.sort_reason_learned_correspondent)
    "learned_type" -> stringResource(Res.string.sort_reason_learned_type)
    "learned_name" -> stringResource(Res.string.sort_reason_learned_name)
    "same_correspondent" -> stringResource(Res.string.sort_reason_same_correspondent, s.n)
    "same_type" -> stringResource(Res.string.sort_reason_same_type, s.n)
    "similar_names" -> stringResource(Res.string.sort_reason_similar_names, s.n)
    "model" -> stringResource(Res.string.sort_reason_model)
    else -> s.shortReason
}

/**
 * The review list: each file with the folders ERI suggests and one tap to move it. Nothing moves until a tap; a folder other people
 * can see asks once more. Compact, one primary action per suggestion, plain words.
 */
@Composable
internal fun SortScreen(env: FilesEnv, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val ctl = remember(env) { SortController(env.backend, env.locale) }
    val state by ctl.state.collectAsState()
    LaunchedEffect(ctl) { ctl.load() }
    val spaces by produceState<List<Space>>(emptyList(), env) { value = (env.repo.spaces() as? FilesLoad.Ready)?.data.orEmpty() }
    var pickFor by remember { mutableStateOf<String?>(null) }
    val siblings = state.rows.map { it.item.name }
    // everything added here lands in the To sort folder: the destination is this screen, nothing asks for a space
    val uploads = env.uploads
    var queuedNotice by remember { mutableStateOf(false) }
    fun queue(files: List<PickedFile>) {
        val up = uploads ?: return
        scope.launch {
            val folder = ctl.open() ?: return@launch
            for (f in files) up.enqueue(folder.space, folder.path, f.name, f.size, f.ref, siblings)
            env.kickUploads?.invoke()
            queuedNotice = true
        }
    }
    val add = if (uploads != null) env.local.rememberFilePicker { queue(it) } else null
    val scan = if (uploads != null) env.local.rememberDocumentScanner { queue(listOf(it)) } else null
    val netScan = if (uploads != null) rememberNetScanner(env) { queue(listOf(it)) } else null
    var addMenu by remember { mutableStateOf(false) }
    if (uploads != null) {
        val done by uploads.finished.collectAsState()
        LaunchedEffect(done) { if (done > 0) ctl.load() }
    }
    Dialog(onClose, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
          Box(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().screenInsets()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
                    Text(stringResource(Res.string.sort_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f).semantics { heading() })
                    IconButton({ scope.launch { ctl.load() } }) { Icon(Icons.Default.Refresh, stringResource(Res.string.retry)) }
                }
                when (state.phase) {
                    SortController.Phase.LOADING -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    SortController.Phase.FAILED -> state.error?.let { ErrorBox(it) { scope.launch { ctl.load() } } }
                    SortController.Phase.UNAVAILABLE -> Text(stringResource(Res.string.sort_empty_title), Modifier.padding(24.dp))
                    SortController.Phase.READY -> SortList(env, ctl, state, spaces, scan ?: add) { pickFor = it }
                }
            }
            if (add != null || scan != null || netScan != null) Box(Modifier.align(Alignment.BottomEnd).padding(16.dp)) {
                FloatingActionButton({ addMenu = true }) { Icon(Icons.Default.Add, stringResource(Res.string.action_add)) }
                DropdownMenu(addMenu, { addMenu = false }) {
                    if (scan != null) DropdownMenuItem({ Text(stringResource(Res.string.action_scan_document)) }, { addMenu = false; scan() }, leadingIcon = { Icon(Icons.Default.DocumentScanner, null) })
                    if (netScan != null) DropdownMenuItem({ Text(stringResource(Res.string.netscan_title)) }, { addMenu = false; netScan() }, leadingIcon = { Icon(Icons.Default.Scanner, null) })
                    if (add != null) DropdownMenuItem({ Text(stringResource(Res.string.action_upload)) }, { addMenu = false; add() }, leadingIcon = { Icon(Icons.Default.UploadFile, null) })
                }
            }
          }
        }
    }
    if (queuedNotice) AlertDialog({ queuedNotice = false }, text = { Text(stringResource(Res.string.sort_queued)) }, confirmButton = { TextButton({ queuedNotice = false }) { Text(stringResource(Res.string.dialog_ok)) } })
    val rowId = pickFor
    if (rowId != null) {
        val row = state.rows.firstOrNull { it.id == rowId }
        if (row == null) pickFor = null
        else {
            val picker = remember(rowId, spaces) { FolderPicker(env.repo, spaces, now = env.nowMs) }
            Dialog({ pickFor = null }, FullScreen) {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.screenInsets()) {
                        Text(stringResource(Res.string.move_title, row.item.name), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(start = 16.dp, top = 16.dp, end = 16.dp))
                        FolderPickerContent(picker, stringResource(Res.string.move_here), { pickFor = null }, { d, _ ->
                            pickFor = null
                            scope.launch { ctl.moveTo(rowId, SortTarget(d.space, d.id)) }
                        })
                    }
                }
            }
        }
    }
    state.rows.firstOrNull { it.confirm != null }?.let { r ->
        val t = r.confirm!!
        val name = r.suggestions.firstOrNull { it.folderId == t.folderId }?.folderPath ?: r.item.name
        AlertDialog(
            onDismissRequest = { scope.launch { ctl.load() } },
            title = { Text(stringResource(Res.string.sort_confirm_title)) },
            text = { Text(stringResource(Res.string.sort_confirm_body, name)) },
            confirmButton = { TextButton({ scope.launch { ctl.moveTo(r.id, t, confirmed = true) } }) { Text(stringResource(Res.string.sort_confirm_yes)) } },
            dismissButton = { TextButton({ scope.launch { ctl.load() } }) { Text(stringResource(Res.string.dialog_cancel)) } },
        )
    }
}

@Composable
private fun SortList(env: FilesEnv, ctl: SortController, state: SortController.State, spaces: List<Space>, firstAdd: (() -> Unit)?, pick: (String) -> Unit) {
    val scope = rememberCoroutineScope()
    if (state.moved > 0) Text(stringResource(Res.string.sort_moved, state.moved), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), color = MaterialTheme.colorScheme.primary)
    if (state.needConfirm > 0) Text(stringResource(Res.string.sort_need_confirm, state.needConfirm), Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
    if (state.rows.isEmpty()) {
        Column(Modifier.padding(24.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(Res.string.sort_empty_title), style = MaterialTheme.typography.titleMedium)
            Text(stringResource(Res.string.sort_empty_body), color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (firstAdd != null) Button(firstAdd, Modifier.fillMaxWidth().heightIn(min = 56.dp)) { Text(stringResource(Res.string.sort_scan)) }
        }
        return
    }
    if (state.analysis == "off") Text(stringResource(Res.string.sort_analysis_off), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
        if (state.unsuggested.isNotEmpty()) Button({ scope.launch { ctl.suggest() } }) { Text(stringResource(Res.string.sort_suggest_all)) }
        if (state.selected.isEmpty()) {
            if (state.rows.any { it.top != null }) TextButton({ ctl.selectAllSuggested() }) { Text(stringResource(Res.string.sort_select_suggested)) }
        } else {
            FilledTonalButton({ scope.launch { ctl.moveSelected() } }) { Text(stringResource(Res.string.sort_move_selected, state.selected.size)) }
            TextButton({ ctl.clearSelection() }) { Text(stringResource(Res.string.sort_clear_selection)) }
        }
    }
    HorizontalDivider()
    LazyColumn(Modifier.fillMaxSize()) {
        items(state.rows, key = { it.id }) { r ->
            SortRowView(env, state.space, r, r.id in state.selected, { ctl.toggle(r.id) }, { s -> scope.launch { ctl.move(r.id, s) } }, { pick(r.id) }, { ctl.skip(r.id) })
            HorizontalDivider()
        }
    }
}

@Composable
private fun SortRowView(env: FilesEnv, space: String, r: SortController.Row, selected: Boolean, onToggle: () -> Unit, onMove: (SortSuggestion) -> Unit, onOther: () -> Unit, onSkip: () -> Unit) {
    val busy = r.busy != SortController.Busy.IDLE
    Column(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(selected, { onToggle() }, enabled = !busy)
            FileThumb(env, space, r.item)
            Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
                Text(FilesFormat.shortName(r.item.name), style = MaterialTheme.typography.bodyLarge, maxLines = 2, overflow = TextOverflow.Ellipsis)
                val kind = listOfNotNull(r.doc?.docType, r.doc?.correspondent).filter { it.isNotBlank() }.joinToString(" · ")
                if (kind.isNotEmpty()) Text(kind, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        Column(Modifier.padding(start = 56.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            when {
                r.busy == SortController.Busy.SUGGESTING -> Text(stringResource(Res.string.sort_suggesting), style = MaterialTheme.typography.bodySmall)
                !r.suggested -> Text(stringResource(Res.string.sort_not_asked), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                r.suggestions.isEmpty() -> {
                    Text(stringResource(if (r.analysis == "pending") Res.string.sort_analysis_pending else Res.string.sort_no_suggestion), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                else -> for (s in r.suggestions.take(2)) {
                    FilledTonalButton({ onMove(s) }, enabled = !busy, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) {
                        Text(stringResource(Res.string.sort_move_to, FilePath.name(s.folderPath).ifEmpty { s.folderPath }) + if (s.shared) " · " + stringResource(Res.string.sort_shared_chip) else "", maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    Text(s.space + (if (s.folderPath.isNotEmpty()) " / " + s.folderPath else "") + " — " + reasonText(s), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            r.error?.let { Text(stringResource(errorTextResource(it)), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onOther, enabled = !busy, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.sort_other)) }
                TextButton(onSkip, enabled = !busy, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.sort_skip)) }
            }
        }
    }
}
