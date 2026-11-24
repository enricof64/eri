package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agents_delete
import io.github.enricof64.eri.chatui.resources.agents_edit
import io.github.enricof64.eri.chatui.resources.agents_imported
import io.github.enricof64.eri.chatui.resources.agents_instructions_help
import io.github.enricof64.eri.chatui.resources.agents_knowledge
import io.github.enricof64.eri.chatui.resources.agents_knowledge_help
import io.github.enricof64.eri.chatui.resources.agents_look
import io.github.enricof64.eri.chatui.resources.agents_model
import io.github.enricof64.eri.chatui.resources.agents_model_auto
import io.github.enricof64.eri.chatui.resources.agents_name
import io.github.enricof64.eri.chatui.resources.agents_new
import io.github.enricof64.eri.chatui.resources.agents_one_per_line
import io.github.enricof64.eri.chatui.resources.agents_people
import io.github.enricof64.eri.chatui.resources.agents_private
import io.github.enricof64.eri.chatui.resources.agents_public
import io.github.enricof64.eri.chatui.resources.agents_starters
import io.github.enricof64.eri.chatui.resources.agents_tools
import io.github.enricof64.eri.chatui.resources.agents_tools_all
import io.github.enricof64.eri.chatui.resources.agents_tools_custom
import io.github.enricof64.eri.chatui.resources.agents_tools_help
import io.github.enricof64.eri.chatui.resources.agents_tools_none
import io.github.enricof64.eri.chatui.resources.agents_unmapped
import io.github.enricof64.eri.chatui.resources.agents_visibility
import io.github.enricof64.eri.chatui.resources.cancel
import io.github.enricof64.eri.chatui.resources.close
import io.github.enricof64.eri.chatui.resources.project_description
import io.github.enricof64.eri.chatui.resources.project_instructions
import io.github.enricof64.eri.chatui.resources.project_owner
import io.github.enricof64.eri.chatui.resources.project_owner_me
import io.github.enricof64.eri.chatui.resources.save
import io.github.enricof64.eri.chatui.resources.shared_with
import io.github.enricof64.eri.chatui.resources.studio_b_approval_hint
import io.github.enricof64.eri.chatui.resources.studio_b_ask_approval
import io.github.enricof64.eri.chatui.resources.studio_b_extra
import io.github.enricof64.eri.chatui.resources.studio_b_g_all
import io.github.enricof64.eri.chatui.resources.studio_b_g_all_server
import io.github.enricof64.eri.chatui.resources.studio_b_g_builtin
import io.github.enricof64.eri.chatui.resources.studio_b_g_count
import io.github.enricof64.eri.chatui.resources.studio_b_g_device
import io.github.enricof64.eri.chatui.resources.studio_b_remove
import io.github.enricof64.eri.chatui.resources.studio_b_replace
import io.github.enricof64.eri.chatui.resources.studio_b_template_pick
import io.github.enricof64.eri.chatui.resources.studio_b_template_replace
import io.github.enricof64.eri.chatui.resources.studio_b_trusted
import io.github.enricof64.eri.chatui.resources.studio_b_versions
import io.github.enricof64.eri.chatui.resources.studio_b_write
import io.github.enricof64.eri.chatui.resources.studio_b_write_hint
import io.github.enricof64.eri.chatui.resources.studio_b_write_tool
import io.github.enricof64.eri.chatui.resources.studio_b_write_undo
import io.github.enricof64.eri.chatui.resources.studio_b_writing
import io.github.enricof64.eri.chatui.resources.studio_export
import io.github.enricof64.eri.chatui.resources.studio_v_confirm
import io.github.enricof64.eri.chatui.resources.studio_v_current
import io.github.enricof64.eri.chatui.resources.studio_v_empty
import io.github.enricof64.eri.chatui.resources.studio_v_hint
import io.github.enricof64.eri.chatui.resources.studio_v_n
import io.github.enricof64.eri.chatui.resources.studio_v_restore

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import io.github.enricof64.eri.chatui.composer.ModelRow
import io.github.enricof64.eri.chatui.relativeAge
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.ToolsMode
import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.shared.history.SharePlan
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.AutoAwesomeMosaic
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.History
import androidx.compose.material.icons.rounded.IosShare
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.TriStateCheckbox
import androidx.compose.ui.state.ToggleableState
import io.github.enricof64.eri.chat.studio.GroupState
import io.github.enricof64.eri.chat.studio.Studio
import io.github.enricof64.eri.chat.studio.ToolGroupKind
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.AgentTool
import io.github.enricof64.eri.shared.history.AgentVersion

// Custom agents (SPEC §17): avatar, starters and the editor. The gallery
// (pick, manage) is AgentGalleryUi.kt.

private val AGENT_COLORS = listOf("#f4b860", "#7fd6c8", "#b3a6ff", "#ff8a80", "#8ab4f8", "#a5d6a7", "#f48fb1", "#cfd8dc")
private val AGENT_EMOJIS = listOf("🤖", "🎬", "🍳", "🌱", "📚", "💼", "🧾", "✈️", "🎵", "🩺", "🛠️", "💡")

@Composable
fun AgentAvatar(agent: ChatAgent?, size: Dp = 32.dp) {
    // redesign v1: the orb for the assistant, a Material icon + colour dot for an agent
    AgentGlyph(agent, size = size)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun StarterPrompts(starters: List<String>, onPick: (String) -> Unit) {
    if (starters.isEmpty()) return
    FlowRow(
        Modifier.widthIn(max = 640.dp).padding(horizontal = Space.lg),
        horizontalArrangement = Arrangement.spacedBy(Space.sm, Alignment.CenterHorizontally),
        verticalArrangement = Arrangement.spacedBy(Space.sm),
    ) {
        starters.take(AgentForm.MAX_STARTERS).forEach { s ->
            OutlinedCard(onClick = { onPick(s) }, modifier = Modifier.widthIn(max = 300.dp)) {
                Text(s, style = MaterialTheme.typography.bodyMedium, maxLines = 3, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(horizontal = Space.md, vertical = Space.sm))
            }
        }
    }
}

@Composable
fun agentScope(a: ChatAgent): String = when {
    a.source == "openwebui" -> stringResource(Res.string.agents_imported)
    a.visibility == AgentForm.EVERYONE -> stringResource(Res.string.agents_public)
    a.visibility == AgentForm.PEOPLE && !a.shared -> stringResource(Res.string.agents_people)
    a.shared -> stringResource(Res.string.shared_with, a.owner.orEmpty())
    else -> stringResource(Res.string.agents_private)
}

/**
 * The Agent Studio's support of the builder (SPEC §17.7): templates, the
 * instructions writer, versions, export. null = the plain editor.
 */
class AgentEditorStudio(
    val templates: List<AgentTemplate>,
    val writing: Boolean,
    val busy: Boolean,
    /** Loads the templates (once). */
    val onLoad: () -> Unit,
    /** «Aiutami a scriverle»: the form → the drafted instructions. */
    val onWrite: (AgentForm, (String) -> Unit) -> Unit,
    val versions: List<AgentVersion>?,
    val versionsLoading: Boolean,
    val onVersions: (ChatAgent) -> Unit,
    val onCloseVersions: () -> Unit,
    val onRestore: (ChatAgent, Int) -> Unit,
    val onExport: (ChatAgent) -> Unit,
)

/**
 * New or edited agent, full screen (the Studio's builder): look, instructions
 * (templates, «help me write them»), model, tools grouped by source, starters,
 * reference documents, who can use it; versions and export for a saved one.
 * [initial] pre-fills a new agent (a template, a tool source's draft).
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun AgentEditor(
    existing: ChatAgent?,
    catalogue: AgentCatalogue?,
    sharedAccounts: List<String>,
    saving: Boolean,
    onLoadCatalogue: () -> Unit,
    onDismiss: () -> Unit,
    onSave: (AgentForm) -> Unit,
    onDelete: (() -> Unit)?,
    initial: AgentForm? = null,
    studio: AgentEditorStudio? = null,
    /** SPEC §447: the share plan; null = not an administrator (the sharing section stays hidden). */
    share: SharePlan? = null,
    /** Asks for the plan of these tools (null = all) and persons (null = not «people»). */
    onLoadShare: (List<String>?, List<String>?) -> Unit = { _, _ -> },
) {
    LaunchedEffect(Unit) { onLoadCatalogue(); studio?.onLoad?.invoke() }
    var f by remember(existing, initial) { mutableStateOf(initial ?: AgentForm.of(existing)) }
    LaunchedEffect(f.toolsMode, f.tools, f.sharedWith, f.visibility) {
        if (existing?.editable == false) return@LaunchedEffect
        onLoadShare(
            when (f.toolsMode) { ToolsMode.ALL -> null; ToolsMode.NONE -> emptyList(); ToolsMode.CUSTOM -> f.tools.sorted() },
            if (f.visibility == AgentForm.PEOPLE) f.sharedWith.sorted() else null,
        )
    }
    // «Aiutami a scriverle» keeps one level of undo
    var prevInstructions by remember(existing, initial) { mutableStateOf<String?>(null) }
    var pendingTemplate by remember { mutableStateOf<AgentTemplate?>(null) }
    var confirmRestore by remember { mutableStateOf<Int?>(null) }
    val editable = existing?.editable != false
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize().imePadding(), color = MaterialTheme.colorScheme.surface) {
            Column(Modifier.fillMaxSize()) {
                Row(Modifier.fillMaxWidth().padding(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onDismiss) { Icon(Icons.Rounded.Close, stringResource(Res.string.cancel)) }
                    Text(stringResource(if (existing == null) Res.string.agents_new else Res.string.agents_edit),
                        style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f),
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                    if (studio != null && existing != null) {
                        if (editable) IconButton(onClick = { studio.onVersions(existing) }) {
                            Icon(Icons.Rounded.History, stringResource(Res.string.studio_b_versions))
                        }
                        IconButton(onClick = { studio.onExport(existing) }, enabled = !studio.busy) {
                            Icon(Icons.Rounded.IosShare, stringResource(Res.string.studio_export))
                        }
                    }
                    TextButton(onClick = { onSave(f) }, enabled = f.valid && !saving && editable) { Text(stringResource(Res.string.save)) }
                }
                Column(
                    Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = Space.lg, vertical = Space.sm),
                    verticalArrangement = Arrangement.spacedBy(Space.md),
                ) {
                    OutlinedTextField(f.name, { f = f.copy(name = it) }, singleLine = true,
                        label = { Text(stringResource(Res.string.agents_name)) }, modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(f.description, { f = f.copy(description = it) }, maxLines = 3,
                        label = { Text(stringResource(Res.string.project_description)) }, modifier = Modifier.fillMaxWidth())

                    Label(Res.string.agents_look)
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        (listOfNotNull(f.emoji.takeIf { it.isNotBlank() && it !in AGENT_EMOJIS }) + AGENT_EMOJIS).forEach { e ->
                            Box(
                                Modifier.size(38.dp).clip(MaterialTheme.shapes.extraSmall)
                                    .background(if (f.emoji == e) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainerHigh)
                                    .clickable { f = f.copy(emoji = if (f.emoji == e) "" else e) },
                                contentAlignment = Alignment.Center,
                            ) { Text(e) }
                        }
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                        AGENT_COLORS.forEach { c ->
                            val col = parseColor(c) ?: return@forEach
                            Box(
                                Modifier.size(28.dp).clip(CircleShape).background(col)
                                    .then(if (f.color == c) Modifier.border(3.dp, MaterialTheme.colorScheme.onSurface, CircleShape) else Modifier)
                                    .clickable { f = f.copy(color = if (f.color == c) null else c) },
                            )
                        }
                    }

                    if (studio != null && editable) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                            if (studio.templates.isNotEmpty()) Box {
                                var open by remember { mutableStateOf(false) }
                                OutlinedButton(onClick = { open = true }) {
                                    Icon(Icons.Rounded.AutoAwesomeMosaic, null, Modifier.size(18.dp))
                                    Spacer(Modifier.width(6.dp))
                                    Text(stringResource(Res.string.studio_b_template_pick))
                                }
                                DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                                    studio.templates.forEach { t ->
                                        DropdownMenuItem(
                                            text = { Text(listOfNotNull(t.emoji, t.name).joinToString(" ")) },
                                            onClick = {
                                                open = false
                                                if (f.instructions.isBlank()) f = Studio.applyTemplate(f, t) else pendingTemplate = t
                                            },
                                        )
                                    }
                                }
                            }
                            OutlinedButton(
                                onClick = {
                                    studio.onWrite(f) { text ->
                                        prevInstructions = f.instructions
                                        f = f.copy(instructions = text)
                                    }
                                },
                                enabled = !studio.writing && (f.name.isNotBlank() || f.description.isNotBlank() || f.instructions.isNotBlank()),
                            ) {
                                if (studio.writing) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                                else Icon(Icons.Rounded.AutoAwesome, null, Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text(stringResource(if (studio.writing) Res.string.studio_b_writing else Res.string.studio_b_write))
                            }
                            prevInstructions?.let { prev ->
                                TextButton(onClick = { f = f.copy(instructions = prev); prevInstructions = null }) {
                                    Text(stringResource(Res.string.studio_b_write_undo))
                                }
                            }
                        }
                    }
                    OutlinedTextField(f.instructions, { f = f.copy(instructions = it) }, minLines = 5, maxLines = 14,
                        label = { Text(stringResource(Res.string.project_instructions)) },
                        supportingText = {
                            Text(stringResource(if (studio != null) Res.string.studio_b_write_hint else Res.string.agents_instructions_help))
                        },
                        modifier = Modifier.fillMaxWidth())

                    Label(Res.string.agents_model)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        FilterChip(selected = f.model == null, onClick = { f = f.copy(model = null) },
                            label = { Text(stringResource(Res.string.agents_model_auto)) })
                        catalogue?.models?.forEach { m ->
                            // SPEC §197: the model's own name and a coloured tag of where it runs
                            FilterChip(selected = f.model == m.id, onClick = { f = f.copy(model = m.id) },
                                label = { ModelRow(m.label ?: m.id, m.location) })
                        }
                    }

                    Label(Res.string.agents_tools)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        listOf(
                            ToolsMode.ALL to Res.string.agents_tools_all,
                            ToolsMode.NONE to Res.string.agents_tools_none,
                            ToolsMode.CUSTOM to Res.string.agents_tools_custom,
                        ).forEach { (mode, label) ->
                            FilterChip(selected = f.toolsMode == mode, onClick = { f = f.copy(toolsMode = mode) },
                                label = { Text(stringResource(label)) })
                        }
                    }
                    if (f.toolsMode == ToolsMode.CUSTOM) {
                        if (catalogue == null) CircularProgressIndicator(Modifier.size(22.dp))
                        else ToolPicker(catalogue.tools, f.tools) { f = f.copy(tools = it) }
                    }
                    Text(stringResource(Res.string.agents_tools_help), style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                    if (existing?.unmappedTools?.isNotEmpty() == true) {
                        Text(stringResource(Res.string.agents_unmapped, existing.unmappedTools.joinToString(", ")),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }

                    OutlinedTextField(f.starters, { f = f.copy(starters = it) }, minLines = 2, maxLines = 8,
                        label = { Text(stringResource(Res.string.agents_starters)) },
                        supportingText = { Text(stringResource(Res.string.agents_one_per_line)) },
                        modifier = Modifier.fillMaxWidth())
                    OutlinedTextField(f.knowledge, { f = f.copy(knowledge = it) }, minLines = 2, maxLines = 6,
                        label = { Text(stringResource(Res.string.agents_knowledge)) },
                        supportingText = { Text(stringResource(Res.string.agents_knowledge_help)) },
                        modifier = Modifier.fillMaxWidth())

                    Label(Res.string.agents_visibility)
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        FilterChip(selected = f.visibility != AgentForm.EVERYONE && f.visibility != AgentForm.PEOPLE,
                            onClick = { f = f.copy(visibility = AgentForm.PRIVATE) },
                            label = { Text(stringResource(Res.string.agents_private)) })
                        FilterChip(selected = f.visibility == AgentForm.EVERYONE, onClick = { f = f.copy(visibility = AgentForm.EVERYONE) },
                            label = { Text(stringResource(Res.string.agents_public)) })
                        if (share != null || f.visibility == AgentForm.PEOPLE) {
                            FilterChip(selected = f.visibility == AgentForm.PEOPLE, onClick = { f = f.copy(visibility = AgentForm.PEOPLE) },
                                label = { Text(stringResource(Res.string.agents_people)) })
                        }
                    }
                    if (share != null && (f.visibility == AgentForm.EVERYONE || f.visibility == AgentForm.PEOPLE)) {
                        AgentShareSection(f, share) { f = it }
                    }
                    if (existing == null && sharedAccounts.isNotEmpty()) {
                        Label(Res.string.project_owner)
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            FilterChip(selected = f.owner == null, onClick = { f = f.copy(owner = null) },
                                label = { Text(stringResource(Res.string.project_owner_me)) })
                            sharedAccounts.forEach { a ->
                                FilterChip(selected = f.owner == a, onClick = { f = f.copy(owner = a) }, label = { Text(a) })
                            }
                        }
                    }
                    if (onDelete != null) {
                        TextButton(onClick = onDelete) {
                            Text(stringResource(Res.string.agents_delete), color = MaterialTheme.colorScheme.error)
                        }
                    }
                    Spacer(Modifier.size(Space.xl))
                }
            }

            pendingTemplate?.let { t ->
                AlertDialog(
                    onDismissRequest = { pendingTemplate = null },
                    title = { Text(listOfNotNull(t.emoji, t.name).joinToString(" ")) },
                    text = { Text(stringResource(Res.string.studio_b_template_replace)) },
                    confirmButton = { TextButton(onClick = { f = Studio.applyTemplate(f, t); pendingTemplate = null }) {
                        Text(stringResource(Res.string.studio_b_replace))
                    } },
                    dismissButton = { TextButton(onClick = { pendingTemplate = null }) { Text(stringResource(Res.string.cancel)) } },
                )
            }
            if (studio != null && existing != null && (studio.versions != null || studio.versionsLoading)) {
                VersionsDialog(studio.versions, studio.versionsLoading, onDismiss = studio.onCloseVersions,
                    onRestore = { n -> confirmRestore = n })
            }
            confirmRestore?.let { n ->
                AlertDialog(
                    onDismissRequest = { confirmRestore = null },
                    title = { Text(stringResource(Res.string.studio_v_n, n)) },
                    text = { Text(stringResource(Res.string.studio_v_confirm, n)) },
                    confirmButton = { TextButton(onClick = {
                        confirmRestore = null
                        if (studio != null && existing != null) studio.onRestore(existing, n)
                    }) { Text(stringResource(Res.string.studio_v_restore)) } },
                    dismissButton = { TextButton(onClick = { confirmRestore = null }) { Text(stringResource(Res.string.cancel)) } },
                )
            }
        }
    }
}

/**
 * The tools an agent may use, grouped by source (SPEC §17.7): ERI's built-in
 * tools, one group per connected server (its whole-server pattern selects
 * also tools added later), the phone (`device:*`). Write tools show whether
 * they ask for approval.
 */
@Composable
private fun ToolPicker(catalogue: List<AgentTool>, selected: Set<String>, onChange: (Set<String>) -> Unit) {
    val groups = remember(catalogue) { Studio.toolGroups(catalogue) }
    var open by remember { mutableStateOf(setOf<String>()) }
    Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        groups.forEach { g ->
            val state = Studio.groupState(g, selected)
            val isOpen = g.key in open || state == GroupState.SOME
            val title = when (g.kind) {
                ToolGroupKind.BUILTIN -> stringResource(Res.string.studio_b_g_builtin)
                ToolGroupKind.DEVICE -> stringResource(Res.string.studio_b_g_device)
                ToolGroupKind.SERVER -> g.server
            }
            val count = if (state == GroupState.ALL) g.tools.size else g.tools.count { it.name in selected }
            OutlinedCard(Modifier.fillMaxWidth()) {
                Row(
                    Modifier.fillMaxWidth().clickable { open = if (g.key in open) open - g.key else open + g.key }
                        .padding(end = Space.sm),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    TriStateCheckbox(
                        state = when (state) {
                            GroupState.ALL -> ToggleableState.On
                            GroupState.SOME -> ToggleableState.Indeterminate
                            GroupState.NONE -> ToggleableState.Off
                        },
                        onClick = { onChange(Studio.toggleGroup(selected, g, state != GroupState.ALL)) },
                    )
                    Column(Modifier.weight(1f)) {
                        Text(title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        val sub = listOfNotNull(
                            stringResource(Res.string.studio_b_g_count, count, g.tools.size),
                            g.pattern?.takeIf { state == GroupState.ALL && it in selected },
                        )
                        Text(sub.joinToString(" · "), style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant, fontFamily = FontFamily.Monospace)
                    }
                    Icon(if (isOpen) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, null,
                        tint = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (isOpen) {
                    if (g.pattern != null) Text(
                        stringResource(if (g.kind == ToolGroupKind.SERVER) Res.string.studio_b_g_all_server else Res.string.studio_b_g_all),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(horizontal = Space.md),
                    )
                    g.tools.forEach { t ->
                        val on = Studio.isSelected(selected, t.name, g)
                        Row(
                            Modifier.fillMaxWidth().clickable { onChange(Studio.toggleTool(selected, t.name, g, !on)) },
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Checkbox(checked = on, onCheckedChange = { onChange(Studio.toggleTool(selected, t.name, g, it)) })
                            Column(Modifier.weight(1f).padding(end = Space.sm)) {
                                Text(t.tool ?: t.name, style = MaterialTheme.typography.bodyMedium, fontFamily = FontFamily.Monospace)
                                if (t.description.isNotBlank() && t.description != t.tool) Text(t.description,
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 2, overflow = TextOverflow.Ellipsis)
                                if (t.risk == "write") Text(
                                    stringResource(Res.string.studio_b_write_tool) + " · " +
                                        stringResource(if (t.needsApproval && !t.trusted) Res.string.studio_b_ask_approval else Res.string.studio_b_trusted),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = if (t.trusted) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.tertiary,
                                )
                            }
                        }
                    }
                }
            }
        }
        if (groups.any { g -> g.tools.any { it.risk == "write" } }) {
            Text(stringResource(Res.string.studio_b_approval_hint), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        val extra = Studio.extraSelected(selected, groups)
        if (extra.isNotEmpty()) {
            Text(stringResource(Res.string.studio_b_extra), style = MaterialTheme.typography.labelMedium)
            extra.forEach { n ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(n, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, modifier = Modifier.weight(1f))
                    IconButton(onClick = { onChange(selected - n) }) {
                        Icon(Icons.Rounded.Close, stringResource(Res.string.studio_b_remove, n), Modifier.size(18.dp))
                    }
                }
            }
        }
    }
}

/** The agent's stored versions; restoring one makes it a new version (nothing is lost). */
@Composable
private fun VersionsDialog(versions: List<AgentVersion>?, loading: Boolean, onDismiss: () -> Unit, onRestore: (Int) -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.studio_b_versions)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.studio_v_hint), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                when {
                    loading -> CircularProgressIndicator(Modifier.size(22.dp))
                    versions.isNullOrEmpty() -> Text(stringResource(Res.string.studio_v_empty))
                    else -> versions.forEachIndexed { i, v ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Column(Modifier.weight(1f)) {
                                Text(stringResource(Res.string.studio_v_n, v.n) +
                                    if (i == 0) " · " + stringResource(Res.string.studio_v_current) else "",
                                    style = MaterialTheme.typography.titleSmall)
                                val meta = listOfNotNull(v.createdAt?.let { relativeAge(it) }, v.createdBy, v.note)
                                if (meta.isNotEmpty()) Text(meta.joinToString(" · "), style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text(listOf(v.snapshot.name, v.snapshot.instructions.take(120)).filter { it.isNotBlank() }.joinToString(" — "),
                                    style = MaterialTheme.typography.bodySmall, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            }
                            if (i > 0) TextButton(onClick = { onRestore(v.n) }) { Text(stringResource(Res.string.studio_v_restore)) }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close)) } },
    )
}

@Composable
internal fun Label(res: StringResource) {
    Text(stringResource(res), style = MaterialTheme.typography.labelMedium)
}
