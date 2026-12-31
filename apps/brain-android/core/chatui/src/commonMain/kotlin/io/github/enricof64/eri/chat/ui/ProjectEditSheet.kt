// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.history.ProjectLook
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * New or edited project (SPEC §21.8): a near full-height bottom sheet, the same container as «Seleziona modello»
 * ([ModelPickerSheet]) — title and close on top, the form scrolling in the middle (the keyboard never covers the
 * field being typed in), «Annulla» / «Salva» pinned at the bottom. Name, description, instructions for the assistant,
 * icon and colour (the pick is ringed and ticked, with a live preview), default agent and — for a new one — the
 * shared account it belongs to.
 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
fun ProjectDialog(
    existing: HistoryProject?,
    sharedAccounts: List<String>,
    onDismiss: () -> Unit,
    /**
     * «Cartella Nextcloud» (SPEC §21.7): drawn by the caller for the project's
     * owner (null = the user) with the folders being edited; null = no field.
     */
    folderField: (@Composable (owner: String?, folders: List<KnowledgeFolder>, setFolders: (List<KnowledgeFolder>) -> Unit) -> Unit)? = null,
    onSave: (name: String, description: String, instructions: String, icon: String?, color: String?, owner: String?,
             folders: List<KnowledgeFolder>?) -> Unit,
    /** Agents for the "Default agent" field (SPEC §17); called with the pick right before [onSave]. */
    agents: List<ChatAgent> = emptyList(),
    assistantName: String = "",
    onDefaultAgent: (String?) -> Unit = {},
) {
    val c = BrainTheme.colors
    var defaultAgent by rememberSaveable { mutableStateOf(existing?.defaultAgentId) }
    var name by rememberSaveable { mutableStateOf(existing?.name ?: "") }
    var description by rememberSaveable { mutableStateOf(existing?.description ?: "") }
    var instructions by rememberSaveable { mutableStateOf(existing?.instructions ?: "") }
    var icon by rememberSaveable { mutableStateOf(existing?.icon?.takeIf { it.isNotBlank() }) }
    var color by rememberSaveable { mutableStateOf(existing?.color?.takeIf { it.isNotBlank() }) }
    var owner by rememberSaveable { mutableStateOf<String?>(null) }
    val initialFolders = existing?.knowledgeFolders.orEmpty()
    var folders by remember { mutableStateOf(initialFolders) }
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet, containerColor = c.bg) {
        Column(Modifier.fillMaxWidth().fillMaxHeight().imePadding().navigationBarsPadding()) {
            Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(if (existing == null) Res.string.new_project else Res.string.edit_project),
                    style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s17), color = c.t1, modifier = Modifier.weight(1f))
                val closeLabel = stringResource(Res.string.close)
                Box(Modifier.size(32.dp).clip(CircleShape).background(c.s2).clickable(role = Role.Button, onClick = onDismiss)
                    .semantics { contentDescription = closeLabel }, contentAlignment = Alignment.Center) {
                    Icon(Icons.Rounded.Close, null, Modifier.size(18.dp), tint = c.t1)
                }
            }
            Column(
                Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
                verticalArrangement = Arrangement.spacedBy(Space.sm),
            ) {
                OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(Res.string.project_name)) }, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(description, { description = it }, maxLines = 3, label = { Text(stringResource(Res.string.project_description)) }, modifier = Modifier.fillMaxWidth())
                if (existing?.system != true) {
                    OutlinedTextField(instructions, { instructions = it }, minLines = 3, maxLines = 8,
                        label = { Text(stringResource(Res.string.project_instructions)) },
                        supportingText = { Text(stringResource(Res.string.project_instructions_help)) },
                        modifier = Modifier.fillMaxWidth())
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    LookTile(icon, color, 44)
                    Text(stringResource(Res.string.project_icon), style = MaterialTheme.typography.labelMedium)
                }
                FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ProjectLook.ICONS.forEach { i -> IconChoice(i, ProjectLook.same(icon, i)) { icon = ProjectLook.toggle(icon, i) } }
                }
                Text(stringResource(Res.string.project_color), style = MaterialTheme.typography.labelMedium)
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    ProjectLook.COLORS.forEach { hex ->
                        val col = parseColor(hex) ?: return@forEach
                        ColorChoice(col, ProjectLook.same(color, hex)) { color = ProjectLook.toggle(color, hex) }
                    }
                }
                if (existing?.system != true) DefaultAgentField(agents, assistantName, defaultAgent) { defaultAgent = it }
                if (existing == null && sharedAccounts.isNotEmpty()) {
                    Text(stringResource(Res.string.project_owner), style = MaterialTheme.typography.labelMedium)
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        FilterChip(selected = owner == null, onClick = { if (owner != null) folders = emptyList(); owner = null }, label = { Text(stringResource(Res.string.project_owner_me)) })
                        sharedAccounts.forEach { a -> FilterChip(selected = owner == a, onClick = { if (owner != a) folders = emptyList(); owner = a }, label = { Text(a) }) }
                    }
                }
                if (existing?.system != true) {
                    // the folders live in the owner's account: another owner, other folders
                    folderField?.invoke(existing?.owner ?: owner, folders) { folders = it }
                }
                Spacer(Modifier.width(1.dp))
            }
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedButton(onClick = onDismiss, modifier = Modifier.weight(1f)) { Text(stringResource(Res.string.cancel)) }
                Button(onClick = {
                    onDefaultAgent(defaultAgent)
                    onSave(name, description, instructions, icon, color, owner, folders.takeIf { folderField != null && it != initialFolders })
                    onDismiss()
                }, enabled = name.isNotBlank(), modifier = Modifier.weight(1f)) { Text(stringResource(Res.string.save)) }
            }
        }
    }
}

/** The project's glyph as it will look in the lists: its emoji (or none) on its colour. */
@Composable
internal fun LookTile(icon: String?, color: String?, size: Int) {
    val c = BrainTheme.colors
    val tint = parseColor(color)
    val shape = RoundedCornerShape((size * 0.3f).dp)
    Box(Modifier.size(size.dp).clip(shape).background(tint?.copy(alpha = 0.28f) ?: c.s2)
        .then(if (tint != null) Modifier.border(1.5.dp, tint, shape) else Modifier), contentAlignment = Alignment.Center) {
        if (icon != null) Text(icon, fontSize = (size * 0.5f).sp)
        else Icon(Icons.Rounded.Folder, null, Modifier.size((size * 0.5f).dp), tint = c.t2)
    }
}

@Composable
private fun IconChoice(emoji: String, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.iconTile)
    Box(
        Modifier.size(46.dp).clip(shape).background(if (selected) c.s3 else c.s1)
            .border(if (selected) 2.5.dp else 1.dp, if (selected) c.t1 else c.line, shape)
            .clickable(role = Role.RadioButton, onClick = onClick).semantics { this.selected = selected },
        contentAlignment = Alignment.Center,
    ) {
        Text(emoji, fontSize = BrainFontSize.s22)
        if (selected) Box(Modifier.align(Alignment.TopEnd).padding(2.dp).size(14.dp).clip(CircleShape).background(c.t1), contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Check, null, Modifier.size(10.dp), tint = c.bg)
        }
    }
}

@Composable
private fun ColorChoice(col: androidx.compose.ui.graphics.Color, selected: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(36.dp).clip(CircleShape).background(col)
            .then(if (selected) Modifier.border(3.dp, c.t1, CircleShape) else Modifier)
            .clickable(role = Role.RadioButton, onClick = onClick).semantics { this.selected = selected },
        contentAlignment = Alignment.Center,
    ) {
        if (selected) Icon(Icons.Rounded.Check, null, Modifier.size(18.dp), tint = androidx.compose.ui.graphics.Color.Black)
    }
}
