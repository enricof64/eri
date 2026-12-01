// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.runtime.remember
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.FolderOff
import androidx.compose.material.icons.rounded.Search
import androidx.compose.ui.graphics.Color
import io.github.enricof64.eri.chat.history.ProjectPickerRules
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.Icons
import androidx.compose.material3.Icon
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.history.ConvertUi
import io.github.enricof64.eri.chat.history.MergeUi
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

@Composable
fun RenameDialog(current: String, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    var title by rememberSaveable { mutableStateOf(current) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.rename)) },
        text = { OutlinedTextField(title, { title = it }, singleLine = true, label = { Text(stringResource(Res.string.title)) }) },
        confirmButton = { TextButton(onClick = { onSave(title); onDismiss() }, enabled = title.isNotBlank()) { Text(stringResource(Res.string.save)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

@Composable
fun ConfirmDialog(title: String, text: String, confirm: String, onDismiss: () -> Unit, onConfirm: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = { Text(text) },
        confirmButton = { TextButton(onClick = { onConfirm(); onDismiss() }) { Text(confirm, color = MaterialTheme.colorScheme.error) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

/**
 * «Add to project» bottom sheet: a search field, then one row per project (icon, name, date), the current one ticked, and
 * «No project» first when the chat is in one. A tap moves at once, there is no confirm button. [projects] is already
 * what the chat may be moved to (see `ChatSpaceRules.movableFor`).
 * [status] is one line shown in place of the list (loading, the error, «no projects yet»); iOS reads the list when it opens.
 * [requireChange]: tapping the current project only closes the sheet.
 */
@OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)
@Composable
fun MoveDialog(
    projects: List<HistoryProject>,
    currentProjectId: String?,
    onDismiss: () -> Unit,
    status: String? = null,
    statusIsError: Boolean = false,
    requireChange: Boolean = false,
    /** Show «No project» (the chat is in a project, or was moved here from another space and can go back). */
    canTakeOut: Boolean = currentProjectId != null,
    /** The names of the work spaces the device knows (a project's own `space.name` is the fallback). */
    spaceName: (String) -> String? = { null },
    onMove: (String?) -> Unit,
) {
    var query by rememberSaveable { mutableStateOf("") }
    val targets = remember(projects, query) { ProjectPickerRules.filter(projects.filter { !it.system }, query) }
    val personalTitle = stringResource(Res.string.project_picker_personal)
    val workTemplate = stringResource(Res.string.project_picker_work_space, "\u0000")
    val groups = remember(targets, personalTitle, workTemplate) {
        io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.groups(targets, personalTitle, { workTemplate.replace("\u0000", it) }, spaceName)
    }
    val headers = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.headersShown(groups)
    val months = org.jetbrains.compose.resources.stringArrayResource(Res.array.project_picker_months)
    val sharedTag = stringResource(Res.string.shared)
    fun pick(id: String?) {
        if (!(requireChange && id == currentProjectId)) onMove(id)
        onDismiss()
    }
    androidx.compose.material3.ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp)) {
            Box(Modifier.fillMaxWidth().padding(bottom = 8.dp)) {
                androidx.compose.material3.IconButton(onClick = onDismiss, modifier = Modifier.align(Alignment.CenterStart)) {
                    Icon(Icons.Rounded.Close, stringResource(Res.string.close))
                }
                Text(stringResource(Res.string.project_picker_title), style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.align(Alignment.Center))
            }
            if (status != null) {
                Text(status, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(vertical = 24.dp),
                    color = if (statusIsError) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
            } else {
                OutlinedTextField(
                    query, { query = it }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text(stringResource(Res.string.project_picker_search)) },
                    leadingIcon = { Icon(Icons.Rounded.Search, null) },
                    shape = androidx.compose.foundation.shape.RoundedCornerShape(28.dp),
                )
                LazyColumn(Modifier.fillMaxWidth().heightIn(max = 480.dp).padding(top = 8.dp)) {
                    if (canTakeOut && query.isBlank()) item("none") {
                        ProjectPickerRow(null, stringResource(Res.string.no_project), null, false) { pick(null) }
                    }
                    groups.forEach { g ->
                        if (headers) item("h:" + (g.spaceId ?: "personal")) {
                            Text(g.title, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.padding(start = 4.dp, top = 12.dp, bottom = 2.dp))
                        }
                        items(g.projects, key = { it.id }) { p ->
                            ProjectPickerRow(
                                p, p.name + if (p.shared) " · $sharedTag" else "",
                                ProjectPickerRules.dateLabel(p.updatedAt, months), p.id == currentProjectId,
                            ) { pick(p.id) }
                        }
                    }
                    if (targets.isEmpty()) item("empty") {
                        Text(stringResource(Res.string.project_picker_empty), style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(vertical = 24.dp))
                    }
                    item("end") { Spacer(Modifier.height(24.dp)) }
                }
            }
        }
    }
}

/** One row of the sheet: the project's emoji (or a folder) on its colour, name, date, a tick when it is the current one. */
@Composable
private fun ProjectPickerRow(project: HistoryProject?, name: String, date: String?, selected: Boolean, onClick: () -> Unit) {
    val tint = project?.color?.let { runCatching { Color(("ff" + it.removePrefix("#")).toLong(16)) }.getOrNull() }
        ?: MaterialTheme.colorScheme.surfaceVariant
    Row(
        Modifier.fillMaxWidth().heightIn(min = 68.dp).clip(MaterialTheme.shapes.medium).clickable(onClick = onClick).padding(horizontal = 4.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Box(Modifier.size(40.dp).clip(MaterialTheme.shapes.small).background(tint.copy(alpha = if (project?.color != null) 0.28f else 1f)), contentAlignment = Alignment.Center) {
            val emoji = project?.icon?.takeIf { it.isNotBlank() }
            if (emoji != null) Text(emoji, style = MaterialTheme.typography.titleMedium)
            else Icon(if (project == null) Icons.Rounded.FolderOff else Icons.Rounded.Folder, null,
                tint = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Column(Modifier.weight(1f)) {
            Text(name, style = MaterialTheme.typography.bodyLarge, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (date != null) Text(date, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
        }
        if (selected) Icon(Icons.Rounded.Check, null, tint = MaterialTheme.colorScheme.primary)
    }
}

@Composable
private fun RadioRow(label: String, selected: Boolean, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable(onClick = onClick).padding(vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        RadioButton(selected = selected, onClick = onClick)
        Text(label, style = MaterialTheme.typography.bodyMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

private val PROJECT_ICONS = listOf("📁", "💼", "🏠", "✈️", "💡", "📚", "🛠️", "🎯", "🧪", "💰", "❤️", "🎨")
private val PROJECT_COLORS = listOf("#f4b860", "#7fd6c8", "#b3a6ff", "#ff8a80", "#8ab4f8", "#a5d6a7", "#f48fb1", "#cfd8dc")

/**
 * New or edited project: name, description, instructions for the assistant,
 * icon and colour, and — for a new one — whether it belongs to a shared account.
 */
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
    var defaultAgent by rememberSaveable { mutableStateOf(existing?.defaultAgentId) }
    var name by rememberSaveable { mutableStateOf(existing?.name ?: "") }
    var description by rememberSaveable { mutableStateOf(existing?.description ?: "") }
    var instructions by rememberSaveable { mutableStateOf(existing?.instructions ?: "") }
    var icon by rememberSaveable { mutableStateOf(existing?.icon) }
    var color by rememberSaveable { mutableStateOf(existing?.color) }
    var owner by rememberSaveable { mutableStateOf<String?>(null) }
    val initialFolders = existing?.knowledgeFolders.orEmpty()
    var folders by remember { mutableStateOf(initialFolders) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(if (existing == null) Res.string.new_project else Res.string.edit_project)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedTextField(name, { name = it }, singleLine = true, label = { Text(stringResource(Res.string.project_name)) }, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(description, { description = it }, maxLines = 3, label = { Text(stringResource(Res.string.project_description)) }, modifier = Modifier.fillMaxWidth())
                if (existing?.system != true) {
                    OutlinedTextField(instructions, { instructions = it }, minLines = 3, maxLines = 8,
                        label = { Text(stringResource(Res.string.project_instructions)) },
                        supportingText = { Text(stringResource(Res.string.project_instructions_help)) },
                        modifier = Modifier.fillMaxWidth())
                }
                Text(stringResource(Res.string.project_icon), style = MaterialTheme.typography.labelMedium)
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    PROJECT_ICONS.forEach { i ->
                        Box(
                            Modifier.size(38.dp).clip(MaterialTheme.shapes.extraSmall)
                                .background(if (icon == i) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainerHigh)
                                .clickable { icon = if (icon == i) null else i },
                            contentAlignment = Alignment.Center,
                        ) { Text(i) }
                    }
                }
                Text(stringResource(Res.string.project_color), style = MaterialTheme.typography.labelMedium)
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    PROJECT_COLORS.forEach { c ->
                        val col = parseColor(c) ?: return@forEach
                        Box(
                            Modifier.size(28.dp).clip(CircleShape).background(col)
                                .then(if (color == c) Modifier.border(3.dp, MaterialTheme.colorScheme.onSurface, CircleShape) else Modifier)
                                .clickable { color = if (color == c) null else c },
                        )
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
        },
        confirmButton = {
            TextButton(onClick = {
                onDefaultAgent(defaultAgent)
                onSave(name, description, instructions, icon, color, owner, folders.takeIf { folderField != null && it != initialFolders })
                onDismiss()
            }, enabled = name.isNotBlank()) {
                Text(stringResource(Res.string.save))
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

/** "Default agent" of a project: new chats in it start with this agent (null = the plain assistant). */
@Composable
private fun DefaultAgentField(agents: List<ChatAgent>, assistantName: String, selected: String?, onPick: (String?) -> Unit) {
    var open by remember { mutableStateOf(false) }
    val current = agents.firstOrNull { it.id == selected }
    val none = stringResource(Res.string.project_default_agent_none, assistantName)
    Text(stringResource(Res.string.project_default_agent), style = MaterialTheme.typography.labelMedium)
    Box {
        OutlinedButton(onClick = { open = true }, modifier = Modifier.fillMaxWidth(), shape = MaterialTheme.shapes.medium) {
            AgentAvatar(current, 24.dp)
            Spacer(Modifier.width(Space.sm))
            Text(current?.name ?: none, modifier = Modifier.weight(1f), maxLines = 1, overflow = TextOverflow.Ellipsis)
            Icon(Icons.Rounded.KeyboardArrowDown, null)
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            DropdownMenuItem(text = { Text(none) }, leadingIcon = { AgentAvatar(null, 24.dp) }, onClick = { open = false; onPick(null) })
            agents.forEach { a ->
                DropdownMenuItem(text = { Text(a.name) }, leadingIcon = { AgentAvatar(a, 24.dp) }, onClick = { open = false; onPick(a.id) })
            }
        }
    }
    Text(stringResource(Res.string.project_default_agent_help), style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/**
 * Convert a personal folder to an ERI Work project (SPEC §98.4).
 * Shows target space picker, share chats toggle, preview, and error.
 */
@Composable
fun ConvertDialog(
    c: ConvertUi,
    onTarget: (String) -> Unit,
    onShare: (Boolean) -> Unit,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.convert_dialog_title)) },
        text = {
            Column(
                Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(Space.md),
            ) {
                // Target space picker (only if 2+ targets)
                if (c.targets.size >= 2) {
                    Text(stringResource(Res.string.convert_dialog_target_label), style = MaterialTheme.typography.labelMedium)
                    var expandedTarget by remember { mutableStateOf(false) }
                    Box {
                        OutlinedButton(
                            onClick = { expandedTarget = true },
                            modifier = Modifier.fillMaxWidth(),
                            shape = MaterialTheme.shapes.medium,
                        ) {
                            Text(c.targets.firstOrNull { it.id == c.targetId }?.name ?: "", modifier = Modifier.weight(1f))
                            Icon(Icons.Rounded.KeyboardArrowDown, null)
                        }
                        DropdownMenu(expanded = expandedTarget, onDismissRequest = { expandedTarget = false }) {
                            c.targets.forEach { space ->
                                DropdownMenuItem(
                                    text = { Text(space.name) },
                                    onClick = {
                                        expandedTarget = false
                                        onTarget(space.id)
                                    },
                                )
                            }
                        }
                    }
                    Spacer(Modifier.height(Space.xs))
                }

                // Share chats toggle
                Row(
                    Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable { onShare(!c.shareChats) }.padding(vertical = Space.xs),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Space.sm),
                ) {
                    RadioButton(selected = c.shareChats, onClick = { onShare(true) })
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.convert_dialog_share_label), style = MaterialTheme.typography.bodyMedium)
                    }
                }
                Row(
                    Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable { onShare(false) }.padding(vertical = Space.xs),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Space.sm),
                ) {
                    RadioButton(selected = !c.shareChats, onClick = { onShare(false) })
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.convert_dialog_share_off), style = MaterialTheme.typography.bodySmall)
                    }
                }

                // Preview result
                c.preview?.let { preview ->
                    Spacer(Modifier.height(Space.md))
                    if (preview.chats > 0) {
                        Text(
                            stringResource(Res.string.convert_dialog_preview_chats, preview.chats),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    // Blockers
                    if (c.blockers.isNotEmpty()) {
                        Spacer(Modifier.height(Space.sm))
                        c.blockers.forEach { (key, count) ->
                            val text = when (key) {
                                "foreign_content" -> stringResource(Res.string.convert_block_foreign, count)
                                "code_open" -> stringResource(Res.string.convert_block_code_open, count)
                                "running_turns" -> stringResource(Res.string.convert_block_running, count)
                                "pending_approvals" -> stringResource(Res.string.convert_block_approvals, count)
                                else -> "$key: $count"
                            }
                            Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                        }
                    }
                }

                // Error
                c.error?.let { error ->
                    Spacer(Modifier.height(Space.md))
                    Text(error, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }

                // Loading spinner
                if (c.loading) {
                    Spacer(Modifier.height(Space.md))
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(modifier = Modifier.size(24.dp))
                    }
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = onConfirm,
                enabled = !c.loading && c.preview != null && c.blockers.isEmpty(),
            ) {
                Text(stringResource(Res.string.convert_dialog_confirm))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(stringResource(Res.string.convert_dialog_cancel))
            }
        },
    )
}

/**
 * Merge a personal folder into an existing ERI Work project (SPEC §98.X).
 * Shows target project picker, share chats toggle, preview, and error.
 */
@Composable
fun MergeDialog(
    m: MergeUi,
    onTarget: (String) -> Unit,
    onShare: (Boolean) -> Unit,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.merge_title)) },
        text = {
            Column(
                Modifier
                    .fillMaxWidth()
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(Space.md),
            ) {
                // Target project picker
                Text(stringResource(Res.string.merge_pick_project), style = MaterialTheme.typography.labelMedium)
                LazyColumn(Modifier.heightIn(max = 240.dp)) {
                    items(m.targets, key = { it.id }) { p ->
                        val spaceName = p.space?.name?.let { " · $it" } ?: ""
                        RadioRow(p.name + spaceName, m.targetId == p.id) { onTarget(p.id) }
                    }
                }

                // Share chats toggle
                Row(
                    Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable { onShare(!m.shareChats) }.padding(vertical = Space.xs),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Space.sm),
                ) {
                    RadioButton(selected = m.shareChats, onClick = { onShare(true) })
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.convert_dialog_share_label), style = MaterialTheme.typography.bodyMedium)
                    }
                }
                Row(
                    Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).clickable { onShare(false) }.padding(vertical = Space.xs),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(Space.sm),
                ) {
                    RadioButton(selected = !m.shareChats, onClick = { onShare(false) })
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(Res.string.convert_dialog_share_off), style = MaterialTheme.typography.bodySmall)
                    }
                }

                // Preview result
                m.preview?.let { preview ->
                    Spacer(Modifier.height(Space.md))
                    if (preview.chats > 0) {
                        Text(
                            stringResource(Res.string.merge_chats, preview.chats),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    // Instructions added
                    if (preview.adds.instructions) {
                        Text(
                            stringResource(Res.string.merge_instructions_added),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    // Links to add
                    if (preview.adds.links.isNotEmpty()) {
                        Text(
                            stringResource(Res.string.merge_links_added),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    // Skipped ones
                    if (preview.adds.skipped.isNotEmpty()) {
                        preview.adds.skipped.forEach { skipped ->
                            Text(
                                stringResource(Res.string.merge_skipped, skipped.path),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }

                    // Blockers
                    if (m.blockers.isNotEmpty()) {
                        Spacer(Modifier.height(Space.sm))
                        m.blockers.forEach { (key, count) ->
                            val text = when (key) {
                                "foreign_content" -> stringResource(Res.string.convert_block_foreign, count)
                                "code_open" -> stringResource(Res.string.convert_block_code_open, count)
                                "running_turns" -> stringResource(Res.string.convert_block_running, count)
                                "pending_approvals" -> stringResource(Res.string.convert_block_approvals, count)
                                else -> "$key: $count"
                            }
                            Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                        }
                    }

                    // Folder archived note
                    Text(
                        stringResource(Res.string.merge_folder_archived_note),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }

                // Error
                m.error?.let { error ->
                    Spacer(Modifier.height(Space.md))
                    Text(error, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                }

                // Loading spinner
                if (m.loading) {
                    Spacer(Modifier.height(Space.md))
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        CircularProgressIndicator(modifier = Modifier.size(24.dp))
                    }
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = onConfirm,
                enabled = !m.loading && m.preview != null && m.blockers.isEmpty(),
            ) {
                Text(stringResource(Res.string.merge_confirm))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(stringResource(Res.string.cancel))
            }
        },
    )
}
