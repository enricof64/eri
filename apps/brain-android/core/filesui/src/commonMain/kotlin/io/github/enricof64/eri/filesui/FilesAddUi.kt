// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.DocumentScanner
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.Scanner
import androidx.compose.material.icons.rounded.UploadFile
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.files.UploadState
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
import io.github.enricof64.eri.files.SortController
import io.github.enricof64.eri.files.DownloadsArea
import io.github.enricof64.eri.files.DownloadsRemote
import io.github.enricof64.eri.files.UploadTargets
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

private enum class AddKind { SCAN, NETSCAN, UPLOAD, PHOTOS, FOLDER, DOWNLOAD }

/**
 * The "+" of the spaces list. A space is not a place to put a file in, so it asks WHICH space first (the last one used comes first),
 * then runs the same scan / pick / new-folder flow as inside a folder, at the root of the chosen space. Draws nothing when the person
 * writes nowhere or the platform has no upload queue.
 */
@OptIn(ExperimentalMaterial3Api::class)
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
    // the uploads of this round: the message follows them (in the queue, then uploaded, or needs a look) instead of claiming a delivery
    var queuedIds by remember { mutableStateOf<List<String>>(emptyList()) }
    val jobsNow = uploads?.jobs?.collectAsState()?.value.orEmpty()
    // where the next picked files go inside the chosen space: the root, or this device's Downloads folder
    var folderPath by remember { mutableStateOf("") }
    // the space a new folder is waiting for the network in
    var waitingSpace by remember { mutableStateOf<String?>(null) }
    // kept apart from `notice`: closing the message must not stop the retrying
    var waiting by remember { mutableStateOf<WriteNotice.Waiting?>(null) }

    fun queue(f: io.github.enricof64.eri.filesui.PickedFile) {
        val t = target ?: return
        if (uploads == null) return
        val r = uploads.enqueue(t.name, folderPath, f.name, f.size, f.ref)
        if (r is EnqueueResult.Rejected) notice = WriteNotice.Failed(r.error())
        else { queued = t.name; if (r is EnqueueResult.Queued) queuedIds = queuedIds + r.job.localId }
        env.kickUploads?.invoke()
    }
    val pick = if (uploads != null && targets.isNotEmpty()) env.local.rememberFilePicker { files -> files.forEach { queue(it) } } else null
    val photos = if (uploads != null && targets.isNotEmpty()) env.local.rememberPhotoPicker { files, skipped -> files.forEach { queue(it) }; if (skipped > 0) notice = WriteNotice.PhotosSkipped(skipped) } else null
    val scan = if (uploads != null && targets.isNotEmpty()) env.local.rememberDocumentScanner { queue(it) } else null
    val netScan = if (targets.isNotEmpty()) rememberNetScanner(env) { queue(it) } else null
    val canFolder = targets.isNotEmpty()
    val downloads = env.downloadsLabel
    if (pick == null && photos == null && scan == null && netScan == null && !canFolder) return

    Box(modifier) {
        FloatingActionButton({ menu = true }, Modifier.padding(16.dp)) { Icon(Icons.Rounded.Add, stringResource(Res.string.action_add)) }
        DropdownMenu(menu, { menu = false }) {
            if (scan != null) DropdownMenuItem({ Text(stringResource(Res.string.action_scan_document)) }, { menu = false; kind = AddKind.SCAN; choosing = true }, leadingIcon = { Icon(Icons.Rounded.DocumentScanner, null) })
            if (netScan != null) DropdownMenuItem({ Text(stringResource(Res.string.netscan_title)) }, { menu = false; kind = AddKind.NETSCAN; choosing = true }, leadingIcon = { Icon(Icons.Rounded.Scanner, null) })
            if (pick != null) DropdownMenuItem({ Text(stringResource(Res.string.action_upload)) }, { menu = false; kind = AddKind.UPLOAD; choosing = true }, leadingIcon = { Icon(Icons.Rounded.UploadFile, null) })
            if (photos != null) DropdownMenuItem({ Text(stringResource(Res.string.action_upload_photos)) }, { menu = false; kind = AddKind.PHOTOS; choosing = true }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) })
            if (pick != null && downloads != null) DropdownMenuItem({ Text(stringResource(Res.string.action_save_downloads)) }, { menu = false; kind = AddKind.DOWNLOAD; choosing = true }, leadingIcon = { Icon(Icons.Rounded.UploadFile, null) })
            if (canFolder) DropdownMenuItem({ Text(stringResource(Res.string.action_new_folder)) }, { menu = false; kind = AddKind.FOLDER; choosing = true }, leadingIcon = { Icon(Icons.Rounded.CreateNewFolder, null) })
        }
    }

    if (choosing) {
        val quick = kind == AddKind.SCAN || kind == AddKind.NETSCAN || kind == AddKind.UPLOAD || kind == AddKind.PHOTOS
        ModalBottomSheet({ choosing = false }) {
            SpaceChooserSheetContent(targets, last, inbox = quick, quick = quick, onCancel = { choosing = false }, onChoose = { c ->
                choosing = false
                folderPath = ""
                fun go(s: Space) {
                    target = s
                    when (kind) {
                        AddKind.SCAN -> scan?.invoke()
                        AddKind.NETSCAN -> netScan?.invoke()
                        AddKind.UPLOAD -> pick?.invoke()
                        AddKind.PHOTOS -> photos?.invoke()
                        AddKind.DOWNLOAD -> scope.launch {
                            // the folder must exist before the queue sends into it (a second call finds it)
                            runCatching { DownloadsRemote.ensureDeviceFolder(env.backend, s.name, downloads.orEmpty()) }
                                .onSuccess { folderPath = DownloadsArea.folderFor(downloads.orEmpty()); pick?.invoke() }
                                .onFailure { notice = WriteNotice.Failed(it as? FilesError ?: FilesError.Unreachable(it.message.orEmpty(), it)) }
                        }
                        AddKind.FOLDER -> naming = true
                        null -> Unit
                    }
                }
                val chosen = c.space
                if (chosen != null) { last = chosen.name; go(chosen) }
                else scope.launch {
                    // To sort is made on demand; the files go to its folder, the assistant suggests where they belong
                    val f = SortController(env.backend).open()
                    if (f == null) notice = WriteNotice.Failed(FilesError.NotFound())
                    else { go(spaces.firstOrNull { it.name == f.space } ?: Space(name = f.space, writable = true)); folderPath = f.path }
                }
            })
        }
    }
    val t = target
    if (naming && t != null) {
        // a name problem stays inside the dialog, under the field
        var problem by remember { mutableStateOf<FilesError?>(null) }
        var busy by remember { mutableStateOf(false) }
        NameDialog(stringResource(Res.string.action_new_folder), "", { naming = false }, error = problem?.let { folderNameProblemText(it) }, onEdit = { problem = null }) { name ->
            if (!busy) {
                busy = true
                scope.launch {
                    val w = WriteController(env.backend, t.name, { OpIds.newId() }, { env.nowMs() / 1000 }, env.names)
                    when (val r = w.mkdir("", name)) {
                        is WriteResult.Failed -> if (r.error.isNameProblem()) { problem = r.error; busy = false } else { naming = false; notice = WriteNotice.Failed(r.error) }
                        is WriteResult.Done -> { naming = false; notice = null; queued = t.name }
                        is WriteResult.Unknown -> { naming = false; notice = lostAnswer(r.op); waiting = notice as? WriteNotice.Waiting; waitingSpace = t.name }
                    }
                }
            }
        }
    }
    AutoSettleWaiting(waiting, { op ->
        WriteController(env.backend, waitingSpace.orEmpty(), { OpIds.newId() }, { env.nowMs() / 1000 }, env.names).settle(op)
    }) { r ->
        when (r) {
            is WriteResult.Failed -> notice = WriteNotice.Failed(r.error)
            else -> { queued = waitingSpace; notice = null }
        }
        waiting = null
    }
    notice?.let { n ->
        val text = when (n) { is WriteNotice.Failed -> stringResource(errorTextResource(n.error)); is WriteNotice.Unknown -> stringResource(Res.string.add_unknown); is WriteNotice.Waiting -> stringResource(Res.string.write_waiting); is WriteNotice.PhotosSkipped -> pluralStringResource(Res.plurals.photos_not_uploaded, n.count, n.count) }
        AlertDialog({ notice = null }, text = { Text(text) }, confirmButton = { TextButton({ notice = null }) { Text(stringResource(Res.string.dialog_ok)) } })
    }
    queued?.let { name ->
        val mine = jobsNow.filter { it.localId in queuedIds }
        val text = when {
            queuedIds.isEmpty() -> stringResource(Res.string.add_queued, name)
            mine.any { it.state == UploadState.BLOCKED } -> stringResource(Res.string.add_blocked, name)
            // a finished job leaves the list, so "not in the list any more" is "arrived"
            mine.all { it.state == UploadState.DONE } -> stringResource(Res.string.add_uploaded, name)
            // the last attempt failed for lack of network: say it waits for the network, not that it is about to leave
            mine.any { it.lastError?.endsWith("network") == true } -> stringResource(Res.string.add_waiting_network, name)
            else -> stringResource(Res.string.add_in_queue, name)
        }
        val close = { queued = null; queuedIds = emptyList() }
        AlertDialog(close, text = { Text(text, Modifier.semantics { liveRegion = LiveRegionMode.Polite }) }, confirmButton = { TextButton(close) { Text(stringResource(Res.string.dialog_ok)) } })
    }
}
