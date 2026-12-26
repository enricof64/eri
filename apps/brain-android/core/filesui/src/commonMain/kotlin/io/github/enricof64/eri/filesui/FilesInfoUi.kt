// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.Member
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** What the sheet shows: the listed [entry], refreshed from the server (`item_get` adds the document analysis, versions and lock). */
private class InfoData(val item: FileItem, val members: List<Member>?, val failed: Boolean)

internal fun kindLabel(item: FileItem): StringResource =
    if (item.isDir) Res.string.kind_folder else when (FileKinds.of(item.name)) {
        PreviewKind.IMAGE -> Res.string.kind_image
        PreviewKind.PDF -> Res.string.kind_pdf
        PreviewKind.TEXT -> Res.string.kind_text
        PreviewKind.MARKDOWN -> Res.string.kind_markdown
        PreviewKind.CODE -> Res.string.kind_code
        PreviewKind.AUDIO -> Res.string.kind_audio
        PreviewKind.VIDEO -> Res.string.kind_video
        PreviewKind.OFFICE -> Res.string.kind_office
        PreviewKind.ARCHIVE -> Res.string.kind_archive
        PreviewKind.UNKNOWN -> Res.string.kind_unknown
    }

/**
 * "Info" of a row: name, place, size, dates, type, who has access and, when the server has read the file, what the assistant extracted
 * (title, type, correspondent, dates, amount, summary, tags, deadlines: [io.github.enricof64.eri.files.DocInfo]). Nothing is invented: a
 * field the server did not send is not drawn. The list of people is the owner's view of the SPACE (the server shows it to nobody else).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun InfoSheet(env: FilesEnv, space: String, entry: Entry, role: SpaceRole, onClose: () -> Unit) {
    val data by produceState<InfoData?>(null, space, entry.item.id, entry.item.etag) {
        val fresh = runCatching { env.backend.item(space, entry.item.id) }.getOrNull()
        val members = if (FilesGate.allowed(FilesAction.SEE_MEMBERS, env.backend.capabilities, role)) runCatching { env.backend.members(space).members }.getOrNull() else null
        value = InfoData(fresh ?: entry.item, members, fresh == null)
    }
    ModalBottomSheet(onClose) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp).padding(bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(Res.string.info_title), style = MaterialTheme.typography.titleLarge)
            val d = data
            val item = d?.item ?: entry.item
            Row2(stringResource(Res.string.info_name), item.name)
            Row2(stringResource(Res.string.info_path), entry.path.ifEmpty { "/" })
            Row2(stringResource(Res.string.info_space), space)
            Row2(stringResource(Res.string.info_type), stringResource(kindLabel(item)) + FileKinds.extension(item.name).let { if (it.isEmpty() || item.isDir) "" else " (.$it)" })
            if (!item.isDir) Row2(stringResource(Res.string.info_size), FilesFormat.size(item.size))
            FilesFormat.date(item.mtime).takeIf { it.isNotEmpty() }?.let { Row2(stringResource(Res.string.info_modified), it) }
            item.versions?.takeIf { it > 1 }?.let { Row2(stringResource(Res.string.info_versions), it.toString()) }
            item.lockedBy?.takeIf { it.owner.isNotEmpty() }?.let { Row2(stringResource(Res.string.info_locked), it.owner) }
            if (d == null) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
            d?.members?.let { m ->
                Text(stringResource(Res.string.info_shared_with), style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(top = 12.dp))
                if (m.isEmpty()) Text(stringResource(Res.string.info_shared_nobody))
                for (p in m) Row2(p.member, stringResource(when (SpaceRole.parse(p.role)) { SpaceRole.OWNER -> Res.string.info_role_owner; SpaceRole.WRITE -> Res.string.info_role_write; SpaceRole.READ -> Res.string.info_role_read }))
            }
            if (!item.isDir && d != null) {
                Text(stringResource(Res.string.info_document_section), style = MaterialTheme.typography.labelLarge, modifier = Modifier.padding(top = 12.dp))
                val doc = item.doc
                if (doc == null) Text(stringResource(Res.string.info_doc_none), color = MaterialTheme.colorScheme.onSurfaceVariant)
                else {
                    doc.title?.takeIf { it.isNotBlank() }?.let { Row2(stringResource(Res.string.info_doc_title), it) }
                    doc.docType?.takeIf { it.isNotBlank() }?.let { Row2(stringResource(Res.string.info_doc_type), it) }
                    doc.correspondent?.takeIf { it.isNotBlank() }?.let { Row2(stringResource(Res.string.info_doc_correspondent), it) }
                    doc.docDate?.takeIf { it.isNotBlank() }?.let { Row2(stringResource(Res.string.info_doc_date), it) }
                    doc.amount?.takeIf { it.isNotBlank() }?.let { Row2(stringResource(Res.string.info_doc_amount), it + (doc.currency?.let { c -> " $c" } ?: "")) }
                    doc.lang?.takeIf { it.isNotBlank() }?.let { Row2(stringResource(Res.string.info_doc_language), it) }
                    if (doc.tags.isNotEmpty()) Row2(stringResource(Res.string.info_doc_tags), doc.tags.joinToString(", "))
                    for (dl in doc.deadlines) Row2(stringResource(Res.string.info_doc_deadlines), listOf(dl.due, dl.kind, dl.description).filter { it.isNotBlank() }.joinToString(" · "))
                    doc.summary?.takeIf { it.isNotBlank() }?.let {
                        Text(stringResource(Res.string.info_doc_summary), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
                        SelectionContainer { Text(it, style = MaterialTheme.typography.bodyMedium) }
                    }
                }
            }
        }
    }
}

@Composable
private fun Row2(k: String, v: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(k, Modifier.widthIn(min = 96.dp, max = 140.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        SelectionContainer { Text(v, style = MaterialTheme.typography.bodyMedium) }
    }
}
