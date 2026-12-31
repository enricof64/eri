// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.shape.RoundedCornerShape
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainTheme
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
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.heightIn
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import kotlinx.coroutines.launch
import io.github.enricof64.eri.files.DocTags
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
import io.github.enricof64.eri.ui.theme.BrainType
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
    var saved by remember(entry.item.id) { mutableStateOf<FileItem?>(null) }
    var editing by remember(entry.item.id) { mutableStateOf(false) }
    var tagText by remember(entry.item.id) { mutableStateOf("") }
    var tagError by remember(entry.item.id) { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    val canTag = FilesGate.allowed(FilesAction.RENAME, env.backend.capabilities, role)
    ModalBottomSheet(onClose, shape = RoundedCornerShape(topStart = Radii.sheet, topEnd = Radii.sheet), containerColor = BrainTheme.colors.s1) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 24.dp).padding(bottom = 32.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(stringResource(Res.string.info_title), style = BrainType.topBarTitle)
            val d = data
            val item = d?.item ?: entry.item
            Row2(stringResource(Res.string.info_name), item.name)
            Row2(stringResource(Res.string.info_path), entry.path.ifEmpty { "/" })
            Row2(stringResource(Res.string.info_space), space)
            Row2(stringResource(Res.string.info_type), stringResource(kindLabel(item)) + FileKinds.extension(item.name).let { if (it.isEmpty() || item.isDir) "" else " (.$it)" })
            if (!item.isDir) Row2(stringResource(Res.string.info_size), FilesFormat.size(item.size))
            dateText(item.mtime).takeIf { it.isNotEmpty() }?.let { Row2(stringResource(Res.string.info_modified), it) }
            item.versions?.takeIf { it > 1 }?.let { Row2(stringResource(Res.string.info_versions), it.toString()) }
            item.lockedBy?.takeIf { it.owner.isNotEmpty() }?.let { Row2(stringResource(Res.string.info_locked), it.owner) }
            if (d == null) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
            d?.members?.let { m ->
                Text(stringResource(Res.string.info_shared_with), style = BrainType.label, modifier = Modifier.padding(top = 12.dp))
                if (m.isEmpty()) Text(stringResource(Res.string.info_shared_nobody))
                for (p in m) Row2(p.member, stringResource(when (SpaceRole.parse(p.role)) { SpaceRole.OWNER -> Res.string.info_role_owner; SpaceRole.WRITE -> Res.string.info_role_write; SpaceRole.READ -> Res.string.info_role_read }))
            }
            if (!item.isDir && d != null) {
                Text(stringResource(Res.string.info_document_section), style = BrainType.label, modifier = Modifier.padding(top = 12.dp))
                val doc = (saved ?: item).doc
                if (doc == null) Text(stringResource(Res.string.info_doc_none), color = BrainTheme.colors.t2)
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
                        Text(stringResource(Res.string.info_doc_summary), style = BrainType.meta, color = BrainTheme.colors.t2, modifier = Modifier.padding(top = 4.dp))
                        SelectionContainer { Text(it, style = BrainType.body) }
                        // written by the server's local model, never by a person and never by a cloud model: said plainly
                        if (doc.source != "person") Text(stringResource(Res.string.info_doc_ai_note), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                    }
                }
                if (canTag) {
                    if (!editing) TextButton({ tagText = DocTags.format(doc?.tags.orEmpty()); tagError = false; editing = true }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.info_tags_edit)) }
                    else {
                        OutlinedTextField(tagText, { tagText = it }, Modifier.fillMaxWidth(), label = { Text(stringResource(Res.string.info_tags_hint)) }, singleLine = true, isError = tagError, shape = RoundedCornerShape(Radii.field))
                        if (tagError) Text(stringResource(Res.string.info_tags_failed), color = MaterialTheme.colorScheme.error, style = BrainType.bodySmall)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            TextButton({ editing = false }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.dialog_cancel)) }
                            Button({
                                scope.launch {
                                    runCatching { env.backend.setDocTags(space, item.id, DocTags.parse(tagText)) }
                                        .onSuccess { saved = it; editing = false; tagError = false }
                                        .onFailure { tagError = true }
                                }
                            }, Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.info_tags_save)) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Row2(k: String, v: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(k, Modifier.widthIn(min = 96.dp, max = 140.dp), style = BrainType.meta, color = BrainTheme.colors.t2)
        SelectionContainer { Text(v, style = BrainType.body) }
    }
}
