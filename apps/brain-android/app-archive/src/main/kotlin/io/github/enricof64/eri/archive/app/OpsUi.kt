// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.content.Context
import android.content.Intent
import android.webkit.MimeTypeMap
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.FileProvider
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.ops.LocalOps
import io.github.enricof64.eri.archive.ops.Paste
import io.github.enricof64.eri.archive.ops.PasteKind
import io.github.enricof64.eri.archive.ops.PastePlan
import java.io.File

/** What an operation did, in counts: the screen turns it into one sentence (spec 1000.2: a result is told, never a silent change). */
internal data class OpSummary(val done: Int, val failed: Int, val why: LocalOps.Why? = null, val originalsStay: Boolean = false)

internal fun whyRes(w: LocalOps.Why?): Int = when (w) {
    LocalOps.Why.NOT_FOUND -> R.string.ops_why_not_found
    LocalOps.Why.EXISTS -> R.string.ops_why_exists
    LocalOps.Why.INTO_ITSELF -> R.string.ops_why_into_itself
    LocalOps.Why.PROTECTED -> R.string.ops_why_protected
    LocalOps.Why.BAD_NAME -> R.string.ops_why_bad_name
    LocalOps.Why.DENIED -> R.string.ops_why_denied
    LocalOps.Why.NO_SPACE -> R.string.ops_why_no_space
    else -> R.string.ops_why_other
}

/** The sentence under an operation: how many went well, and the first reason for the ones that did not. */
@Composable
internal fun summaryText(s: OpSummary): String {
    val ok = if (s.done > 0) pluralStringResource(R.plurals.ops_done_n, s.done, s.done) else ""
    val bad = if (s.failed > 0) pluralStringResource(R.plurals.ops_failed_n, s.failed, s.failed) + " " + stringResource(whyRes(s.why)) else ""
    val stay = if (s.originalsStay && s.done > 0) stringResource(R.string.ops_originals_stay) else ""
    return listOf(ok, stay, bad).filter { it.isNotEmpty() }.joinToString(" ")
}

/** The bottom bar of select mode: Copy, Move, Share, Delete, More (spec 1000.2, screen 3). A button is absent when the gate says no. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun SelectBar(
    count: Int, onCopy: () -> Unit, onMove: (() -> Unit)?, onShare: (() -> Unit)?, onDelete: (() -> Unit)?, onRename: (() -> Unit)?, onAll: () -> Unit, onCancel: () -> Unit,
) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(pluralStringResource(R.plurals.ops_selected, count, count), style = MaterialTheme.typography.titleMedium)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            if (count > 0) {
                OutlinedButton(onCopy, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_copy)) }
                if (onMove != null) OutlinedButton(onMove, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_move)) }
                if (onShare != null) OutlinedButton(onShare, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_share)) }
                if (onRename != null) OutlinedButton(onRename, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_rename)) }
                if (onDelete != null) OutlinedButton(onDelete, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_delete)) }
            }
            OutlinedButton(onAll, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_select_all)) }
            OutlinedButton(onCancel, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_select_done)) }
        }
    }
}

/** What is on the clipboard and what pasting here would do, said before the button (never a surprise). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun PasteBar(count: Int, move: Boolean, plan: PastePlan, paste: () -> Unit, clear: () -> Unit) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(pluralStringResource(if (move) R.plurals.ops_clip_cut else R.plurals.ops_clip_copied, count, count), style = MaterialTheme.typography.titleMedium)
        val note = when (plan.kind) {
            PasteKind.NOT_ALLOWED_HERE -> R.string.ops_paste_not_here
            PasteKind.NOT_SUPPORTED -> R.string.ops_paste_not_supported
            PasteKind.UPLOAD -> if (plan.originalsStay) R.string.ops_paste_upload_stay else R.string.ops_paste_upload
            PasteKind.DOWNLOAD -> if (plan.originalsStay) R.string.ops_paste_download_stay else R.string.ops_paste_download
            else -> null
        }
        if (note != null) Text(stringResource(note), style = MaterialTheme.typography.bodyMedium)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (plan.kind != PasteKind.NOT_ALLOWED_HERE && plan.kind != PasteKind.NOT_SUPPORTED) Button(paste, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_paste_here)) }
            OutlinedButton(clear, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_clip_clear)) }
        }
    }
}

/** A name to type: new folder, rename. The check of the name is the caller's (it knows the neighbours); this only collects it. */
@Composable
internal fun NameDialog(title: Int, initial: String, ok: (String) -> Unit, cancel: () -> Unit) {
    var text by remember { mutableStateOf(initial) }
    AlertDialog(
        onDismissRequest = cancel,
        title = { Text(stringResource(title)) },
        text = { OutlinedTextField(text, { text = it }, singleLine = true, label = { Text(stringResource(R.string.ops_name)) }, modifier = Modifier.fillMaxWidth()) },
        confirmButton = { TextButton({ ok(text.trim()) }, Modifier.heightIn(min = BigTarget), enabled = text.isNotBlank()) { Text(stringResource(R.string.ops_ok)) } },
        dismissButton = { TextButton(cancel, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_cancel)) } },
    )
}

/** Where a deletion goes: the app's trash, the trash of ERI Files, or nowhere (a file server has no trash behind it). */
internal enum class DeleteKind { PHONE, ERIF, SERVER_FINAL }

/**
 * «Delete» always names what goes: the count and the first three names (spec 1000.7). [server] says the files go to the server's trash
 * (kept 30 days there); otherwise they go to the app's trash on the phone (30 days too). Nothing is deleted for good here.
 */
@Composable
internal fun DeleteDialog(names: List<String>, kind: DeleteKind, ok: () -> Unit, cancel: () -> Unit) {
    val (count, first) = Paste.confirmNames(names)
    AlertDialog(
        onDismissRequest = cancel,
        title = { Text(pluralStringResource(R.plurals.ops_delete_title, count, count)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                first.forEach { Text(it, style = MaterialTheme.typography.bodyLarge) }
                if (count > first.size) Text(pluralStringResource(R.plurals.ops_delete_more, count - first.size, count - first.size), style = MaterialTheme.typography.bodyMedium)
                Text(stringResource(when (kind) { DeleteKind.PHONE -> R.string.ops_delete_phone; DeleteKind.ERIF -> R.string.ops_delete_server; DeleteKind.SERVER_FINAL -> R.string.ops_delete_final }), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 8.dp))
            }
        },
        confirmButton = { TextButton(ok, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_delete)) } },
        dismissButton = { TextButton(cancel, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.trash_cancel)) } },
    )
}

/** «Share» of local files: one or many, read-only grants per file through this app's provider; a folder is not a file and is left out by the caller. */
internal fun shareFiles(ctx: Context, files: List<File>) {
    if (files.isEmpty()) return
    val uris = ArrayList(files.map { FileProvider.getUriForFile(ctx, ctx.packageName + ".files", it) })
    val types = files.map { MimeTypeMap.getSingleton().getMimeTypeFromExtension(it.extension.lowercase()) ?: "application/octet-stream" }.distinct()
    val mime = if (types.size == 1) types.first() else "*/*"
    val send = if (uris.size == 1) Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, uris.first())
    else Intent(Intent.ACTION_SEND_MULTIPLE).putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris)
    send.setType(mime).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    // the chooser passes the read grant on to the app picked only through the clip data
    send.clipData = android.content.ClipData.newRawUri(files.first().name, uris.first()).also { c -> uris.drop(1).forEach { c.addItem(android.content.ClipData.Item(it)) } }
    runCatching { ctx.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
}
