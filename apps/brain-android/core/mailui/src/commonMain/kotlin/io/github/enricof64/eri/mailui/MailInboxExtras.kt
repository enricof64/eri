// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedButton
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
import androidx.compose.ui.draw.clip
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ComposeState
import io.github.enricof64.eri.mail.ExtrasState
import io.github.enricof64.eri.mail.FolderInfo
import io.github.enricof64.eri.mail.LabelCover
import io.github.enricof64.eri.mail.MailLabels
import io.github.enricof64.eri.mail.MailQuote
import io.github.enricof64.eri.mail.MailTemplate
import io.github.enricof64.eri.mail.SavedSearch
import io.github.enricof64.eri.mail.ConversationItem
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// ── saved searches ──────────────────────────────────────────────────────────────

/** Asks for the name of the search being saved (pre-filled with its text, so a tap on Save is enough). */
@Composable
internal fun SaveSearchDialog(text: String, onSave: (String) -> Unit, onDismiss: () -> Unit) {
    var name by remember { mutableStateOf(text.take(40)) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.ss_name_title)) },
        text = { OutlinedTextField(name, { name = it.take(80) }, label = { Text(stringResource(Res.string.ss_name_label)) }, singleLine = true, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences)) },
        confirmButton = { TextButton(onClick = { onSave(name) }) { Text(stringResource(Res.string.ss_save_action)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.extras_cancel)) } },
    )
}

/** Rename or delete one saved search. */
@Composable
internal fun SavedSearchDialog(s: SavedSearch, onRename: (String) -> Unit, onDelete: () -> Unit, onDismiss: () -> Unit) {
    var name by remember(s.id) { mutableStateOf(s.name) }
    var confirmDelete by remember(s.id) { mutableStateOf(false) }
    if (confirmDelete) {
        AlertDialog(
            onDismissRequest = { confirmDelete = false },
            title = { Text(stringResource(Res.string.ss_delete_title)) },
            text = { Text(s.name, style = BrainType.bodySmall, color = BrainTheme.colors.t2) },
            confirmButton = { TextButton(onClick = onDelete) { Text(stringResource(Res.string.ss_delete), color = BrainTheme.colors.rose) } },
            dismissButton = { TextButton(onClick = { confirmDelete = false }) { Text(stringResource(Res.string.extras_cancel)) } },
        )
        return
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.ss_rename_title)) },
        text = {
            Column {
                OutlinedTextField(name, { name = it.take(80) }, label = { Text(stringResource(Res.string.ss_name_label)) }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Text(s.text, style = BrainType.meta, color = BrainTheme.colors.t3, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = Space.xs))
            }
        },
        confirmButton = { TextButton(onClick = { onRename(name) }, enabled = name.isNotBlank()) { Text(stringResource(Res.string.ss_rename)) } },
        dismissButton = {
            Row {
                TextButton(onClick = onDismiss) { Text(stringResource(Res.string.extras_cancel)) }
                TextButton(onClick = { confirmDelete = true }) { Text(stringResource(Res.string.ss_delete), color = BrainTheme.colors.rose) }
            }
        },
    )
}

/** The saved searches as tappable rows (in the search page, before anything is typed). */
@Composable
internal fun SavedSearchList(saved: List<SavedSearch>, onPick: (SavedSearch) -> Unit, onManage: (SavedSearch) -> Unit) {
    val colors = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Text(stringResource(Res.string.ss_section), style = BrainType.label, color = colors.t3, modifier = Modifier.padding(horizontal = Space.margin, vertical = Space.xs))
        if (saved.isEmpty()) Text(stringResource(Res.string.ss_empty_hint), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(horizontal = Space.margin))
        saved.forEach { s ->
            Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = 48.dp).clickable(role = Role.Button) { onPick(s) }.padding(start = Space.margin), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text(s.name, style = BrainType.body, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (s.text != s.name) Text(s.text, style = BrainType.meta, color = colors.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                IconButton(onClick = { onManage(s) }) { Icon(Icons.Rounded.Edit, stringResource(Res.string.ss_manage), tint = colors.t2) }
            }
        }
    }
}

// ── reply templates ─────────────────────────────────────────────────────────────

/**
 * The composer's hook: a «Templates» button with the person's templates. One tap puts the filled text above the signature (and the subject,
 * when it is empty). It draws nothing when the server has no templates feature. The recipient's name comes from the message being answered.
 */
@Composable
internal fun TemplatePicker(session: MailSession, s: ComposeState, on: Boolean) {
    if (!on) return
    val ex by session.extras.state.collectAsState()
    var open by remember { mutableStateOf(false) }
    val cc = session.compose
    val thread = session.controller.thread.collectAsState().value
    Row(Modifier.fillMaxWidth()) {
        OutlinedButton(onClick = { open = true }, modifier = Modifier.heightIn(min = 48.dp)) {
            Icon(Icons.Rounded.Description, null, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.tpl_pick), modifier = Modifier.padding(start = Space.xs))
        }
        DropdownMenu(open, { open = false }) {
            if (ex.templates.isEmpty()) DropdownMenuItem({ Text(stringResource(Res.string.tpl_none), style = BrainType.bodySmall) }, onClick = { open = false })
            ex.templates.forEach { t ->
                DropdownMenuItem({ Text(t.name, maxLines = 1, overflow = TextOverflow.Ellipsis) }, onClick = {
                    open = false
                    val who = thread?.messages?.firstOrNull { it.id == s.messageId }?.from?.name?.let(::firstName).orEmpty()
                    session.extras.fill(t, who, "") { f ->
                        if (f != null) {
                            if (f.subject.isNotBlank() && s.subject.isBlank()) cc.setSubject(f.subject)
                            cc.setBody(MailQuote.insertAbove(s.body, f.body))
                        }
                    }
                })
            }
        }
    }
}

/** The first word of a display name, unless the «name» is really an address. */
internal fun firstName(display: String): String = display.trim().takeIf { '@' !in it }?.substringBefore(' ')?.take(60).orEmpty()

/** The templates, in Settings: list, create, edit, delete. Hidden when the server has no templates feature. */
@Composable
internal fun TemplatesSettings(session: MailSession, on: Boolean) {
    if (!on) return
    val colors = BrainTheme.colors
    val ex by session.extras.state.collectAsState()
    var editing by remember { mutableStateOf<MailTemplate?>(null) }
    var creating by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf<MailTemplate?>(null) }
    Text(stringResource(Res.string.tpl_settings), style = BrainType.label, color = colors.t3, modifier = Modifier.padding(top = Space.lg, bottom = Space.xs))
    Text(stringResource(Res.string.tpl_settings_hint), style = BrainType.meta, color = colors.t3)
    if (ex.templates.isEmpty()) Text(stringResource(Res.string.tpl_empty), style = BrainType.bodySmall, color = colors.t2, modifier = Modifier.padding(vertical = Space.sm))
    ex.templates.forEach { t ->
        Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(t.name, style = BrainType.body, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            IconButton(onClick = { editing = t }) { Icon(Icons.Rounded.Edit, stringResource(Res.string.tpl_edit_action), tint = colors.t2) }
            IconButton(onClick = { deleting = t }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.tpl_delete), tint = colors.t2) }
        }
    }
    ex.error?.let { Text(stringResource(Res.string.extras_error, it), style = BrainType.meta, color = colors.rose) }
    OutlinedButton(onClick = { creating = true }, modifier = Modifier.heightIn(min = 48.dp).padding(top = Space.xs)) {
        Icon(Icons.Rounded.Add, null, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.tpl_new), modifier = Modifier.padding(start = Space.xs))
    }
    if (creating || editing != null) TemplateDialog(
        editing, onSave = { name, subject, body, done -> session.extras.saveTemplate(editing?.id, name, subject, body, done) },
        onDismiss = { creating = false; editing = null },
    )
    deleting?.let { t ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text(stringResource(Res.string.tpl_delete_title)) },
            text = { Text(t.name, style = BrainType.bodySmall, color = colors.t2) },
            confirmButton = { TextButton(onClick = { session.extras.deleteTemplate(t); deleting = null }) { Text(stringResource(Res.string.tpl_delete), color = colors.rose) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text(stringResource(Res.string.extras_cancel)) } },
        )
    }
}

@Composable
private fun TemplateDialog(t: MailTemplate?, onSave: (String, String, String, (Boolean) -> Unit) -> Unit, onDismiss: () -> Unit) {
    var name by remember(t?.id) { mutableStateOf(t?.name.orEmpty()) }
    var subject by remember(t?.id) { mutableStateOf(t?.subject.orEmpty()) }
    var body by remember(t?.id) { mutableStateOf(t?.body.orEmpty()) }
    var saving by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(if (t == null) Res.string.tpl_new else Res.string.tpl_edit)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                OutlinedTextField(name, { name = it.take(80) }, label = { Text(stringResource(Res.string.tpl_name)) }, singleLine = true, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences))
                OutlinedTextField(subject, { subject = it.take(200) }, label = { Text(stringResource(Res.string.tpl_subject)) }, singleLine = true, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences))
                OutlinedTextField(body, { body = it.take(8000) }, label = { Text(stringResource(Res.string.tpl_body)) }, minLines = 5, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences))
                Text(stringResource(Res.string.tpl_vars), style = BrainType.meta, color = BrainTheme.colors.t3)
            }
        },
        confirmButton = {
            TextButton(onClick = { saving = true; onSave(name, subject, body) { ok -> saving = false; if (ok) onDismiss() } }, enabled = !saving && name.isNotBlank() && body.isNotBlank()) { Text(stringResource(Res.string.tpl_save)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.extras_cancel)) } },
    )
}

// ── labels ──────────────────────────────────────────────────────────────────────

/** The person's labels with a tick for «on all ticked conversations», a dash for «on some». A tap flips it for the whole selection. */
@Composable
internal fun LabelDialog(items: List<ConversationItem>, labels: List<FolderInfo>, onToggle: (FolderInfo, Boolean) -> Unit, onDismiss: () -> Unit) {
    val colors = BrainTheme.colors
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.lbl_apply_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                if (labels.isEmpty()) Text(stringResource(Res.string.lbl_none), style = BrainType.bodySmall, color = colors.t2)
                labels.forEach { l ->
                    val cover = MailLabels.cover(items, l)
                    Row(Modifier.fillMaxWidth().defaultMinSize(minHeight = 48.dp).clickable(role = Role.Checkbox) { onToggle(l, cover != LabelCover.ALL) }, verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md)) {
                        Icon(when (cover) { LabelCover.ALL -> Icons.Rounded.Check; LabelCover.SOME -> Icons.Rounded.Remove; LabelCover.NONE -> Icons.Rounded.Add }, null, tint = if (cover == LabelCover.NONE) colors.t3 else colors.t1, modifier = Modifier.size(20.dp))
                        Text(l.name.ifBlank { l.id }, style = BrainType.body, color = colors.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                        if (cover == LabelCover.SOME) Text(stringResource(Res.string.lbl_some), style = BrainType.meta, color = colors.t3)
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.action_close)) } },
    )
}

/** The person's own labels on a row, as small text chips under the snippet. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
internal fun LabelChips(names: List<String>) {
    if (names.isEmpty()) return
    val colors = BrainTheme.colors
    androidx.compose.foundation.layout.FlowRow(Modifier.padding(top = 2.dp), horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(2.dp)) {
        names.take(3).forEach { n ->
            Text(n, style = BrainType.meta, color = colors.t2, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.clip(androidx.compose.foundation.shape.RoundedCornerShape(Radii.thumb)).background(colors.s3).padding(horizontal = Space.xs, vertical = 1.dp))
        }
    }
}
