// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.CreateNewFolder
import androidx.compose.material.icons.filled.DocumentScanner
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Scanner
import androidx.compose.material.icons.filled.UploadFile
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.EnqueueResult
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.DownloadsArea
import io.github.enricof64.eri.files.DownloadsRemote
import io.github.enricof64.eri.files.UploadTargets
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

private enum class AddKind { SCAN, NETSCAN, UPLOAD, FOLDER, DOWNLOAD }

/**
 * The "+" of the spaces list. A space is not a place to put a file in, so it asks WHICH space first (the last one used comes first),
 * then runs the same scan / pick / new-folder flow as inside a folder, at the root of the chosen space. Draws nothing when the person
 * writes nowhere or the platform has no upload queue.
 */
@Composable
internal fun SpacesAddButton(env: FilesEnv, spaces: List<Space>, modifier: Modifier = Modifier) {
    val uploads = env.uploads
    val targets = remember(spaces, env.backend.capabilities) { UploadTargets.writable(spaces, env.backend.capabilities) }
    val scope = rememberCoroutineScope()
    var menu by remember { mutableStateOf(false) }
    var kind by remember { mutableStateOf<AddKind?>(null) }
    var choosing by remember { mutableStateOf(false) }
    var target by remember { mutableStateOf<Space?>(null) }
    var naming by remember { mutableStateOf(false) }
    var last by rememberSaveable { mutableStateOf<String?>(null) }
    var notice by remember { mutableStateOf<WriteNotice?>(null) }
    var queued by remember { mutableStateOf<String?>(null) }
    // where the next picked files go inside the chosen space: the root, or this device's Downloads folder
    var folderPath by remember { mutableStateOf("") }

    fun queue(f: io.github.enricof64.eri.filesui.PickedFile) {
        val t = target ?: return
        if (uploads == null) return
        val r = uploads.enqueue(t.name, folderPath, f.name, f.size, f.ref)
        if (r is EnqueueResult.Rejected) notice = WriteNotice.Failed(FilesError.NameExists()) else queued = t.name
        env.kickUploads?.invoke()
    }
    val pick = if (uploads != null && targets.isNotEmpty()) env.local.rememberFilePicker { files -> files.forEach { queue(it) } } else null
    val scan = if (uploads != null && targets.isNotEmpty()) env.local.rememberDocumentScanner { queue(it) } else null
    val netScan = if (targets.isNotEmpty()) rememberNetScanner(env) { queue(it) } else null
    val canFolder = targets.isNotEmpty()
    val downloads = env.downloadsLabel
    if (pick == null && scan == null && netScan == null && !canFolder) return

    Box(modifier) {
        FloatingActionButton({ menu = true }, Modifier.padding(16.dp)) { Icon(Icons.Default.Add, stringResource(Res.string.action_add)) }
        DropdownMenu(menu, { menu = false }) {
            if (scan != null) DropdownMenuItem({ Text(stringResource(Res.string.action_scan_document)) }, { menu = false; kind = AddKind.SCAN; choosing = true }, leadingIcon = { Icon(Icons.Default.DocumentScanner, null) })
            if (netScan != null) DropdownMenuItem({ Text(stringResource(Res.string.netscan_title)) }, { menu = false; kind = AddKind.NETSCAN; choosing = true }, leadingIcon = { Icon(Icons.Default.Scanner, null) })
            if (pick != null) DropdownMenuItem({ Text(stringResource(Res.string.action_upload)) }, { menu = false; kind = AddKind.UPLOAD; choosing = true }, leadingIcon = { Icon(Icons.Default.UploadFile, null) })
            if (pick != null && downloads != null) DropdownMenuItem({ Text(stringResource(Res.string.action_save_downloads)) }, { menu = false; kind = AddKind.DOWNLOAD; choosing = true }, leadingIcon = { Icon(Icons.Default.UploadFile, null) })
            if (canFolder) DropdownMenuItem({ Text(stringResource(Res.string.action_new_folder)) }, { menu = false; kind = AddKind.FOLDER; choosing = true }, leadingIcon = { Icon(Icons.Default.CreateNewFolder, null) })
        }
    }

    if (choosing) {
        // the last used space first and marked: one tap on it is the usual case
        val ordered = targets.sortedBy { it.name != last }
        AlertDialog(
            onDismissRequest = { choosing = false },
            title = { Text(stringResource(Res.string.add_pick_space)) },
            text = {
                Column(Modifier.heightIn(max = 360.dp).verticalScroll(rememberScrollState())) {
                    Text(stringResource(Res.string.add_pick_space_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(bottom = 8.dp))
                    for (s in ordered) ListItem(
                        headlineContent = { Text(s.name, style = MaterialTheme.typography.titleMedium) },
                        supportingContent = if (s.name == last) ({ Text(stringResource(Res.string.add_last_used)) }) else null,
                        leadingContent = { Icon(Icons.Default.Folder, null) },
                        modifier = Modifier.fillMaxWidth().heightIn(min = 56.dp).clickable {
                            choosing = false; target = s; last = s.name
                            folderPath = ""
                            when (kind) {
                                AddKind.SCAN -> scan?.invoke()
                                AddKind.NETSCAN -> netScan?.invoke()
                                AddKind.UPLOAD -> pick?.invoke()
                                AddKind.DOWNLOAD -> scope.launch {
                                    // the folder must exist before the queue sends into it (a second call finds it)
                                    runCatching { DownloadsRemote.ensureDeviceFolder(env.backend, s.name, downloads.orEmpty()) }
                                        .onSuccess { folderPath = DownloadsArea.folderFor(downloads.orEmpty()); pick?.invoke() }
                                        .onFailure { notice = WriteNotice.Failed(it as? FilesError ?: FilesError.Unreachable(it.message.orEmpty(), it)) }
                                }
                                AddKind.FOLDER -> naming = true
                                null -> Unit
                            }
                        },
                    )
                }
            },
            confirmButton = {},
            dismissButton = { TextButton({ choosing = false }) { Text(stringResource(Res.string.dialog_cancel)) } },
        )
    }
    val t = target
    if (naming && t != null) NameDialog(stringResource(Res.string.action_new_folder), "", { naming = false }) { name ->
        naming = false
        scope.launch {
            val w = WriteController(env.backend, t.name, { OpIds.newId() }, { env.nowMs() / 1000 }, env.names)
            when (val r = w.mkdir("", name)) {
                is WriteResult.Done -> { notice = null; queued = t.name }
                is WriteResult.Failed -> notice = WriteNotice.Failed(r.error)
                is WriteResult.Unknown -> notice = WriteNotice.Unknown(r.op)
            }
        }
    }
    notice?.let { n ->
        val text = when (n) { is WriteNotice.Failed -> stringResource(errorTextResource(n.error)); is WriteNotice.Unknown -> stringResource(Res.string.add_unknown) }
        AlertDialog({ notice = null }, text = { Text(text) }, confirmButton = { TextButton({ notice = null }) { Text(stringResource(Res.string.dialog_ok)) } })
    }
    queued?.let { name ->
        AlertDialog({ queued = null }, text = { Text(stringResource(Res.string.add_queued, name)) }, confirmButton = { TextButton({ queued = null }) { Text(stringResource(Res.string.dialog_ok)) } })
    }
}
