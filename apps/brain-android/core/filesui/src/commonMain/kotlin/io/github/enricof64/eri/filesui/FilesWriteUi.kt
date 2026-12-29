// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileOp
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.UploadJob
import io.github.enricof64.eri.files.UploadState
import io.github.enricof64.eri.filesui.resources.*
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
    /** SPEC 1011: link a folder that lives elsewhere into this project folder. */
    data object LinkFolder : WriteDialog
    /** The folder chosen is shared with the person, not theirs: ask before linking it. */
    data class ConfirmSharedLink(val dest: io.github.enricof64.eri.files.Destination) : WriteDialog
}

/** The last write that did not simply succeed: a failure with its text, or an answer lost on the way ([op] is what "check again" asks about). */
internal sealed interface WriteNotice {
    data class Failed(val error: FilesError) : WriteNotice
    data class Unknown(val op: FileOp) : WriteNotice
}

@Composable
internal fun NameDialog(title: String, initial: String, onDismiss: () -> Unit, onOk: (String) -> Unit) {
    var text by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { OutlinedTextField(text, { text = it }, singleLine = true, label = { Text(stringResource(Res.string.name_label)) }) },
        confirmButton = { TextButton({ onOk(text.trim()) }, enabled = text.isNotBlank()) { Text(stringResource(Res.string.dialog_ok)) } },
        dismissButton = { TextButton(onDismiss) { Text(stringResource(Res.string.dialog_cancel)) } },
    )
}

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
        }
        TextButton(onDismiss) { Text(stringResource(Res.string.upload_dismiss)) }
    }
}

/** The uploads of the folder being shown: name, progress, and what a person can do about a job that stopped. */
@Composable
internal fun UploadList(jobs: List<UploadJob>, onCancel: (String) -> Unit, onRetry: (String) -> Unit, onDismiss: (String) -> Unit) {
    for (j in jobs) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)) {
            Text(FilePath.name(j.request.path), style = MaterialTheme.typography.bodyMedium, maxLines = 1)
            when (j.state) {
                UploadState.BLOCKED -> {
                    j.lastError?.let { code -> Text(stringResource(errorTextResource(FilesError.Other(code, 0))), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall) }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(Res.string.upload_needs_you), style = MaterialTheme.typography.labelMedium, modifier = Modifier.weight(1f))
                        TextButton({ onRetry(j.localId) }) { Text(stringResource(Res.string.retry)) }
                        TextButton({ onDismiss(j.localId) }) { Text(stringResource(Res.string.upload_dismiss)) }
                    }
                }
                UploadState.COMMITTING, UploadState.CHECKING -> Text(stringResource(Res.string.upload_in_doubt), style = MaterialTheme.typography.labelMedium)
                else -> {
                    val pct = if (j.request.size <= 0) 0 else ((j.offset * 100) / j.request.size).toInt().coerceIn(0, 100)
                    val label = if (j.state == UploadState.UPLOADING) stringResource(Res.string.upload_running, pct) else stringResource(Res.string.upload_waiting)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(label, style = MaterialTheme.typography.labelMedium, modifier = Modifier.weight(1f))
                        TextButton({ onCancel(j.localId) }) { Text(stringResource(Res.string.upload_cancel)) }
                    }
                    LinearProgressIndicator(progress = { pct / 100f }, modifier = Modifier.fillMaxWidth())
                }
            }
        }
    }
}
