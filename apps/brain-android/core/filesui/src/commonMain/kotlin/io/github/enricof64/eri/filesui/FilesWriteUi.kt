// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.BlockReason
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileOp
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadState
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** What the person is being asked in a dialog of the browse screen. */
internal sealed interface WriteDialog {
    data object NewFolder : WriteDialog
    data class Rename(val item: FileItem) : WriteDialog
    data class Trash(val item: FileItem, val path: String) : WriteDialog
    data class Move(val item: FileItem, val path: String) : WriteDialog
    data class Share(val item: FileItem) : WriteDialog
    data class ShareLink(val item: FileItem) : WriteDialog
    data class Info(val entry: io.github.enricof64.eri.files.Entry) : WriteDialog
    data object NewTextFile : WriteDialog
    /** SPEC 1012: link a folder that lives elsewhere into this project folder. */
    data object LinkFolder : WriteDialog
    /** The folder chosen is shared with the person, not theirs: ask before linking it. */
    data class ConfirmSharedLink(val dest: io.github.enricof64.eri.files.Destination) : WriteDialog
}

/** The last write that did not simply succeed: a failure with its text, or an answer lost on the way ([op] is what "check again" asks about). */
internal sealed interface WriteNotice {
    data class Failed(val error: FilesError) : WriteNotice
    data class Unknown(val op: FileOp) : WriteNotice
    /** A new folder whose answer is missing (usually no network): the SAME operation (same id, so no duplicate) is sent again by itself until the server answers. */
    data class Waiting(val op: FileOp) : WriteNotice
    /** [count] picked photos or videos could not be read (for example kept only in the cloud while there is no network); the others went to the queue. */
    data class PhotosSkipped(val count: Int) : WriteNotice
}

/** How often a waiting write is asked again. */
private const val WAITING_RETRY_MS = 10_000L

/** What a lost answer becomes: a new folder waits for the network and retries by itself; the rest keeps the "check again" question. */
internal fun lostAnswer(op: FileOp): WriteNotice = if (op is FileOp.Mkdir) WriteNotice.Waiting(op) else WriteNotice.Unknown(op)

/**
 * Keeps asking about a [WriteNotice.Waiting] write while it is on screen: [settle] asks the server whether the operation was applied and
 * sends the same operation again otherwise, so it can never be done twice. Stops at the first real answer, which goes to [onResolved].
 */
@Composable
internal fun AutoSettleWaiting(n: WriteNotice?, settle: suspend (FileOp) -> WriteResult, onResolved: (WriteResult) -> Unit) {
    val w = n as? WriteNotice.Waiting ?: return
    LaunchedEffect(w.op.opId) {
        while (true) {
            delay(WAITING_RETRY_MS)
            val r = settle(w.op)
            if (r !is WriteResult.Unknown) { onResolved(r); break }
        }
    }
}

/**
 * A name to type. The cursor is in the field and the keyboard is open as the dialog appears. [error] is a short line under the field
 * (the dialog stays open so the name can be fixed in place); it goes away with the next keystroke ([onEdit]).
 */
@Composable
internal fun NameDialog(title: String, initial: String, onDismiss: () -> Unit, error: String? = null, onEdit: () -> Unit = {}, onOk: (String) -> Unit) {
    var text by remember { mutableStateOf(TextFieldValue(initial, TextRange(0, initial.length))) }
    val focus = remember { FocusRequester() }
    // one frame later: inside a dialog the field is attached after the first composition
    LaunchedEffect(Unit) { withFrameNanos { }; try { focus.requestFocus() } catch (_: IllegalStateException) { } }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            OutlinedTextField(
                text, { if (it.text != text.text) onEdit(); text = it }, singleLine = true, isError = error != null,
                label = { Text(stringResource(Res.string.name_label)) },
                supportingText = error?.let { e -> { Text(e, Modifier.semantics { liveRegion = LiveRegionMode.Polite }) } },
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = { if (text.text.isNotBlank()) onOk(text.text.trim()) }),
                modifier = Modifier.focusRequester(focus),
            )
        },
        confirmButton = { TextButton({ onOk(text.text.trim()) }, enabled = text.text.isNotBlank()) { Text(stringResource(Res.string.dialog_ok)) } },
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

/** A name the server or the list refuses: shown inside the name dialog instead of closing it. */
internal fun FilesError.isNameProblem(): Boolean = this is FilesError.NameExists || this is FilesError.InvalidName

/** The short line under the name field for [e] (a [isNameProblem] error). */
@Composable
internal fun folderNameProblemText(e: FilesError): String =
    if (e is FilesError.NameExists) stringResource(Res.string.folder_name_taken) else stringResource(errorTextResource(e))

@Composable
internal fun ConfirmDialog(text: String, confirm: String, onDismiss: () -> Unit, onOk: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        text = { Text(text) },
        confirmButton = { TextButton(onOk) { Text(confirm) } },
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

@Composable
internal fun WriteNoticeBox(n: WriteNotice, onCheckAgain: (FileOp) -> Unit, onDismiss: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        when (n) {
            is WriteNotice.Failed -> Text(stringResource(errorTextResource(n.error)), color = MaterialTheme.colorScheme.error)
            is WriteNotice.Unknown -> {
                Text(stringResource(Res.string.write_unknown), color = MaterialTheme.colorScheme.error)
                TextButton({ onCheckAgain(n.op) }) { Text(stringResource(Res.string.write_check_again)) }
            }
            is WriteNotice.PhotosSkipped -> Text(pluralStringResource(Res.plurals.photos_not_uploaded, n.count, n.count), color = MaterialTheme.colorScheme.error)
            is WriteNotice.Waiting -> {
                Text(stringResource(Res.string.write_waiting), Modifier.semantics { liveRegion = LiveRegionMode.Polite }, color = MaterialTheme.colorScheme.onSurfaceVariant)
                TextButton({ onCheckAgain(n.op) }) { Text(stringResource(Res.string.write_try_now)) }
            }
        }
        TextButton(onDismiss) { Text(stringResource(Res.string.upload_dismiss)) }
    }
}

/**
 * The uploads of the folder being shown, as ONE chip: how many files are on their way and how far along, one bar, one cancel. A job
 * that stopped and needs a person keeps its own row (name, retry, dismiss): only a person can settle it.
 */
@Composable
internal fun UploadList(jobs: List<UploadJob>, onCancel: (String) -> Unit, onRetry: (String) -> Unit, onDismiss: (String) -> Unit, onKeepBoth: (String) -> Unit = {}, waitingLabel: String? = null) {
    val sum = UploadSummary.of(jobs)
    if (sum.inFlight > 0) {
        val live = jobs.filter { !it.terminal && it.state != UploadState.BLOCKED }
        val label = when {
            sum.sending -> pluralStringResource(Res.plurals.upload_running_n, sum.inFlight, sum.inFlight, sum.percent)
            sum.confirming -> stringResource(Res.string.upload_in_doubt)
            else -> waitingLabel ?: pluralStringResource(Res.plurals.upload_waiting_n, sum.inFlight, sum.inFlight)
        }
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(label, style = BrainType.label, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
                TextButton({ live.forEach { onCancel(it.localId) } }) { Text(stringResource(Res.string.upload_cancel)) }
            }
            if (!sum.confirming) LinearProgressIndicator(progress = { sum.percent / 100f }, modifier = Modifier.fillMaxWidth())
        }
    }
    for (j in sum.blocked) {
        if (j.blocked == BlockReason.CONFLICT) {
            // a file with this name is already there: say so, and let the person keep both or give up; nothing is overwritten
            Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
                Text(FilePath.name(j.request.path), style = BrainType.body, color = BrainTheme.colors.t1, maxLines = 1)
                Text(stringResource(Res.string.upload_name_taken), color = MaterialTheme.colorScheme.error, style = BrainType.meta)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Spacer(Modifier.weight(1f))
                    TextButton({ onKeepBoth(j.localId) }) { Text(stringResource(Res.string.upload_keep_both)) }
                    TextButton({ onDismiss(j.localId) }) { Text(stringResource(Res.string.dialog_cancel)) }
                }
            }
            continue
        }
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
            Text(FilePath.name(j.request.path), style = BrainType.body, color = BrainTheme.colors.t1, maxLines = 1)
            j.lastError?.let { code -> Text(stringResource(errorTextResource(FilesError.Other(code, 0))), color = MaterialTheme.colorScheme.error, style = BrainType.meta) }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.upload_needs_you), style = BrainType.label, color = BrainTheme.colors.t2, modifier = Modifier.weight(1f))
                TextButton({ onRetry(j.localId) }) { Text(stringResource(Res.string.retry)) }
                TextButton({ onDismiss(j.localId) }) { Text(stringResource(Res.string.upload_dismiss)) }
            }
        }
    }
}
