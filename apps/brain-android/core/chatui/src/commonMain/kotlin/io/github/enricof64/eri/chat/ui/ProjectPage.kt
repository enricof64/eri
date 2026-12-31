// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentsState
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryQuery
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** Max length of a project's instructions: eri-brain-api rejects more (`max_length=8000`). */
const val PROJECT_INSTRUCTIONS_MAX = 8000

/**
 * One entry of the ⋮ menu of a project page. [ProjectPageActions.menuExtras] is the extension point: a feature that
 * adds an entry (the future «Share», say) passes it there and needs no change to the page itself.
 */
class ProjectMenuEntry(val label: String, val icon: ImageVector? = null, val onClick: () -> Unit)

/**
 * The rows of a project page that live in other parts of ERI (SPEC §809.3): «Wiki · N». [wikiPages] counts the pages of the
 * project the caller may read (the server counts as the caller); null = the wiki is off or unreachable, and the row is not shown.
 */
interface ProjectHubSource {
    suspend fun wikiPages(brainProjectId: String): Int?
    /** Opens the project in ERI Brain (the «Brain» row); null = this platform cannot, and the row is not shown. */
    val openBrain: ((String) -> Unit)? get() = null
}

/** [ProjectHubSource] over `:core:wiki`'s API, built per call for the active profile. */
class WikiProjectHub(override val openBrain: ((String) -> Unit)? = null, private val api: suspend () -> io.github.enricof64.eri.wiki.WikiApi) : ProjectHubSource {
    override suspend fun wikiPages(brainProjectId: String): Int? =
        try { api().pages(project = brainProjectId).size } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { null }
}

/** What a project's memory needs from a server (read, correct, forget); null where a platform has no such port. */
interface ProjectMemorySource {
    suspend fun list(p: HistoryProject): List<MemoryItem>
    suspend fun update(id: String, text: String)
    suspend fun delete(id: String)
    /** Per-project variants: a source that needs the project (a shared work project's scope) overrides these. */
    suspend fun update(p: HistoryProject, id: String, text: String) = update(id, text)
    suspend fun delete(p: HistoryProject, id: String) = delete(id)
    /** True when the person only reads this project's memory (known after [list]); the sheet then offers no edit. */
    fun readOnly(p: HistoryProject): Boolean = false
}

/**
 * The memory of a WORK project, read and written through the project's own scope on the server
 * (`/v1/history/projects/{id}/memories`): a person the project is shared with sees the project's memories and never the
 * owner's personal ones. A viewer only reads.
 */
class WorkProjectMemory(private val api: suspend () -> io.github.enricof64.eri.shared.net.SharedFoldersApi) : ProjectMemorySource {
    private val writable = mutableMapOf<String, Boolean>()
    override suspend fun list(p: HistoryProject): List<MemoryItem> {
        val d = api().projectMemories(p.id)
        writable[p.id] = d.canWrite
        return d.results
    }
    override suspend fun update(id: String, text: String) = error("needs the project")
    override suspend fun delete(id: String) = error("needs the project")
    override suspend fun update(p: HistoryProject, id: String, text: String) { api().updateProjectMemory(p.id, id, text.trim()) }
    override suspend fun delete(p: HistoryProject, id: String) { api().deleteProjectMemory(p.id, id) }
    override fun readOnly(p: HistoryProject): Boolean = writable[p.id] == false
}

/** A work project's memory comes from its own scope, any other project's from the person's own memories. */
class AutoProjectMemory(private val personal: ProjectMemorySource, private val work: ProjectMemorySource) : ProjectMemorySource {
    private fun pick(p: HistoryProject) = if (p.spaceId != null && !p.brainProjectId.isNullOrBlank()) work else personal
    override suspend fun list(p: HistoryProject) = pick(p).list(p)
    override suspend fun update(id: String, text: String) = personal.update(id, text)
    override suspend fun delete(id: String) = personal.delete(id)
    override suspend fun update(p: HistoryProject, id: String, text: String) = pick(p).update(p, id, text)
    override suspend fun delete(p: HistoryProject, id: String) = pick(p).delete(p, id)
    override fun readOnly(p: HistoryProject) = pick(p).readOnly(p)
}

/**
 * The Second Brain's memories filed under a project: those whose `project` metadata is the project's id, its Brain
 * project id or the slug of its name. The list endpoint has no project filter, so this reads the newest memories and
 * keeps the matching ones.
 */
class SectionsProjectMemory(private val api: suspend () -> SectionsApi) : ProjectMemorySource {
    override suspend fun list(p: HistoryProject): List<MemoryItem> {
        val keys = setOfNotNull(p.id, p.brainProjectId, slugOf(p.name)).filter { it.isNotBlank() }.toSet()
        return api().memories(MemoryQuery(limit = 200)).filter { m ->
            (m.metadata?.get("project") as? JsonPrimitive)?.contentOrNull?.lowercase() in keys.map { it.lowercase() }
        }
    }
    override suspend fun update(id: String, text: String) { api().updateMemory(id, text.trim(), confirm = true) }
    override suspend fun delete(id: String) { api().deleteMemory(id) }

    companion object {
        fun slugOf(name: String): String = name.trim().lowercase().replace(Regex("[^a-z0-9]+"), "-").trim('-')
    }
}

/** Everything a project page does, as callbacks; a null one is a feature this platform / project does not offer. */
class ProjectPageActions(
    val onBack: () -> Unit,
    val onNewChat: () -> Unit,
    /** Details (name, icon, colour, description…): the project dialog. */
    val onEdit: (() -> Unit)? = null,
    val onDelete: (() -> Unit)? = null,
    /** «Make it a project» (moved here from the page body). */
    val onConvert: (() -> Unit)? = null,
    /** «Merge into a project» (moved here from the page body). */
    val onMerge: (() -> Unit)? = null,
    /** «Project files» for a project whose linked folders have no panel of their own. */
    val onFiles: (() -> Unit)? = null,
    /** Saves the custom instructions; null = they are read-only (system / managed project). */
    val onSaveInstructions: ((String) -> Unit)? = null,
    /** Picks the default agent (null = the plain assistant); null = not editable here. */
    val onPickAgent: ((String?) -> Unit)? = null,
    /** «Link folder»: shown in the Context card. */
    val onLinkFolder: (() -> Unit)? = null,
    val memory: ProjectMemorySource? = null,
    /** The «Wiki · N» row (SPEC §809.3); null = not offered. */
    val hub: ProjectHubSource? = null,
    /** How many chats the project has (the «Chat · N» row, SPEC §809.3); null = not known, no row. */
    val chatCount: Int? = null,
    /** The project's «Tasks» section (my tasks filed under it + quick add); null = not offered. */
    val tasks: io.github.enricof64.eri.tasks.ui.ProjectTasksRemote? = null,
    /** The artifacts of the project's chats; null = not offered. */
    val artifacts: List<ArtifactSummary>? = null,
    val onOpenArtifact: (ArtifactSummary) -> Unit = {},
    /** A project with a Work space: opens it in ERI Work (board, tickets, code, maps, links, name and colour); null = no such rows. */
    val onOpenInWork: (() -> Unit)? = null,
    /** Extension point of the ⋮ menu (see [ProjectMenuEntry]). */
    val menuExtras: List<ProjectMenuEntry> = emptyList(),
    /** Pins / unpins the project for the person (⋮ menu); null = not offered. */
    val onPin: ((Boolean) -> Unit)? = null,
    /**
     * Visibility chip under the title. null = the default for a chat project: «Private», or «Shared with <owner>»
     * for a shared account's. Work-space projects show none. The hook for sharing a folder: pass the label of the
     * current sharing and, to make the chip tappable, [onVisibilityClick].
     */
    val visibilityLabel: String? = null,
    val onVisibilityClick: (() -> Unit)? = null,
    /** Replaces the chip altogether (e.g. `SharedWithChip` of the shared folders); null = the default chip. */
    val visibilityChip: (@Composable () -> Unit)? = null,
    /** Shared chat folders (SPEC §805): the «Share…» entry, the «Shared with …» chip and the share sheet; null = not offered. */
    val sharing: ProjectSharing? = null,
    /** The person using the app, for «Leave folder» in the share sheet. */
    val myUserId: String = "",
)

/**
 * The ONE layout of a project and of a chat folder: large title, ⋮ menu, default-agent chip, the Context and
 * Custom-instructions cards side by side, the Memory and Artifacts rows, the chats, and a «+» for a new chat.
 * [context] is the body of the Context sheet (the folders and their files); [chats] adds the chat rows.
 */
@Composable
fun ProjectPageLayout(
    p: HistoryProject,
    agents: List<ChatAgent>,
    assistantName: String,
    actions: ProjectPageActions,
    modifier: Modifier = Modifier,
    context: (@Composable () -> Unit)? = null,
    chats: LazyListScope.() -> Unit,
) {
    val c = BrainTheme.colors
    val agent = agents.firstOrNull { it.id == p.defaultAgentId }
    var sheet by remember(p.id) { mutableStateOf<ProjectSheet?>(null) }
    var pickAgent by remember(p.id) { mutableStateOf(false) }
    val memory = rememberProjectMemory(p, actions.memory)
    val sharing = actions.sharing
    val workProject = p.spaceId != null && !p.brainProjectId.isNullOrBlank()
    LaunchedEffect(p.id, sharing, sharing?.enabled) {
        sharing?.start()
        if (sharing?.enabled == true && !p.system && (p.spaceId == null || workProject)) sharing.load(p)
    }
    val folderShares = sharing?.shares?.get(p.id)
    var shareSheet by remember(p.id) { mutableStateOf(false) }
    val shareLabel = stringResource(Res.string.shared_menu_share)
    // A work project is shared through its project members (the server decides who may: `isOwner`), whatever it links;
    // a personal folder only when it links no document folder / default agent (those read the owner's own connectors).
    val shareEntries = if (sharing != null && folderShares?.isOwner == true && !p.system &&
        (workProject || (p.spaceId == null && !p.managed && p.knowledgeFolders.isEmpty() && p.defaultAgentId == null))) {
        listOf(ProjectMenuEntry(shareLabel) { shareSheet = true })
    } else emptyList()

    // a work project's instructions belong to its chat folder, not to the project: owner and writers edit them
    val saveInstructions: ((String) -> Unit)? = actions.onSaveInstructions
        ?: if (workProject && p.managed && !p.system && sharing != null && folderShares?.canWrite == true) {
            { text: String -> sharing.saveInstructions(p, text) }
        } else null

    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    Box(modifier.fillMaxSize()) {
        LazyColumn(
            Modifier.fillMaxSize(),
            state = listState,
            contentPadding = PaddingValues(bottom = 96.dp),
        ) {
            item("top") { ProjectTopBar(p, actions, shareEntries) }
            item("head") {
                Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    Text(p.name, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (p.description.isNotBlank()) Text(p.description, style = BrainType.bodySmall, color = c.t2)
                    if (actions.visibilityChip != null) actions.visibilityChip.invoke()
                    else if (folderShares != null && folderShares.activeNames.isNotEmpty())
                        io.github.enricof64.eri.chatui.shared.SharedWithChip(folderShares.activeNames, onClick = { shareSheet = true })
                    else {
                        val vis = actions.visibilityLabel
                            ?: if (p.shared && !p.owner.isNullOrBlank()) stringResource(Res.string.project_page_shared_with, p.owner!!)
                            else stringResource(Res.string.project_page_private)
                        AssistChip(onClick = { actions.onVisibilityClick?.invoke() }, enabled = actions.onVisibilityClick != null,
                            label = { Text(vis, maxLines = 1, overflow = TextOverflow.Ellipsis) })
                    }
                    AssistChip(
                        onClick = { if (actions.onPickAgent != null) pickAgent = true },
                        enabled = actions.onPickAgent != null,
                        label = {
                            Text(stringResource(Res.string.project_page_agent_chip, agent?.name ?: io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName)), maxLines = 1, overflow = TextOverflow.Ellipsis)
                        },
                        leadingIcon = { AgentAvatar(agent, 20.dp) },
                    )
                }
            }
            item("cards") {
                Row(
                    Modifier.fillMaxWidth().height(IntrinsicSize.Max).padding(horizontal = Space.gutter, vertical = Space.lg),
                    horizontalArrangement = Arrangement.spacedBy(Space.md),
                ) {
                    ContextCard(p, actions, Modifier.weight(1f).fillMaxHeight()) { sheet = ProjectSheet.CONTEXT }
                    InstructionsCard(p, Modifier.weight(1f).fillMaxHeight()) { sheet = ProjectSheet.INSTRUCTIONS }
                }
            }
            if (actions.memory != null) item("memory") {
                MemoryRow(memory, Modifier.padding(horizontal = Space.gutter)) { sheet = ProjectSheet.MEMORY }
            }
            val hub = actions.hub
            val brainId = p.brainProjectId
            if (brainId != null && actions.chatCount != null) item("chat-row") {
                ProjectRow(stringResource(Res.string.project_page_chat_count, actions.chatCount), null, Modifier.padding(horizontal = Space.gutter, vertical = Space.sm)) {
                    scope.launch { listState.animateScrollToItem((listState.layoutInfo.totalItemsCount - 1).coerceAtLeast(0)) }
                }
            }
            if (hub != null && brainId != null && hub.openBrain != null) item("brain-row") {
                ProjectRow(stringResource(Res.string.project_page_brain), null, Modifier.padding(horizontal = Space.gutter, vertical = Space.sm)) { hub.openBrain?.invoke(brainId) }
            }
            val tasksRemote = actions.tasks
            if (tasksRemote != null && brainId != null && !p.system) item("tasks") {
                val model = remember(p.id, brainId) { io.github.enricof64.eri.tasks.ui.ProjectTasks(tasksRemote, brainId, scope) }
                io.github.enricof64.eri.tasks.screens.ProjectTasksSection(model, Modifier.padding(horizontal = Space.gutter, vertical = Space.sm))
            }
            if (hub != null && brainId != null) item("hub") {
                val pages by androidx.compose.runtime.produceState<Int?>(null, p.id, brainId) {
                    value = hub.wikiPages(brainId)
                }
                pages?.let { n ->
                    ProjectRow(stringResource(Res.string.project_page_wiki_count, n), null, Modifier.padding(horizontal = Space.gutter, vertical = Space.sm)) { }
                }
            }
            actions.onOpenInWork?.let { open ->
                // the project in ERI Brain (Progetti, SPEC 834): the same page, more rows (SPEC §809); the board itself lives there
                item("work") {
                    ProjectRow(stringResource(Res.string.project_page_work), stringResource(Res.string.project_page_work_sub),
                        Modifier.padding(horizontal = Space.gutter, vertical = Space.sm), open)
                }
                if (p.managed) item("work-links") {
                    ProjectRow(stringResource(Res.string.project_page_connections), stringResource(Res.string.work_project_managed),
                        Modifier.padding(horizontal = Space.gutter, vertical = Space.sm), open)
                }
                item("work-settings") {
                    ProjectRow(stringResource(Res.string.project_page_work_settings), stringResource(Res.string.work_project_settings_read_only),
                        Modifier.padding(horizontal = Space.gutter, vertical = Space.sm), open)
                }
            }
            actions.artifacts?.let { list ->
                item("artifacts") {
                    ProjectRow(
                        stringResource(Res.string.project_page_artifacts_count, list.size),
                        null, Modifier.padding(horizontal = Space.gutter, vertical = Space.sm),
                    ) { sheet = ProjectSheet.ARTIFACTS }
                }
            }
            item("chats-head") { Overline(stringResource(Res.string.project_chats), Modifier.padding(start = Space.gutter, top = Space.lg, bottom = Space.sm)) }
            chats()
        }
        FloatingActionButton(
            onClick = actions.onNewChat,
            modifier = Modifier.align(Alignment.BottomEnd).padding(Space.xl),
        ) { Icon(Icons.Rounded.Add, stringResource(Res.string.project_new_chat)) }
    }

    androidx.compose.runtime.LaunchedEffect(shareSheet, p.id) { if (shareSheet && folderShares?.isOwner == true) sharing?.loadPeople(p) }
    if (shareSheet && sharing != null && folderShares != null) io.github.enricof64.eri.chatui.shared.ShareFolderSheet(
        folderShares, actions.myUserId, sharing.errorKey?.let { sharedErrorText(it) },
        people = sharing.people[p.id], peopleLoading = p.id !in sharing.people && p.id !in sharing.peopleFailed,
        onInvite = { who, role -> sharing.invite(p, who, role) },
        onRole = { m, role -> sharing.setRole(p, m, role) },
        onRemove = { m -> sharing.remove(p, m) },
        onDismiss = { shareSheet = false; sharing.clearError() },
    )
    when (sheet) {
        ProjectSheet.INSTRUCTIONS -> InstructionsSheet(p.instructions, saveInstructions) { sheet = null }
        ProjectSheet.MEMORY -> actions.memory?.let { MemorySheet(p, it, memory) { sheet = null } }
        ProjectSheet.CONTEXT -> ContextSheet(p, actions, context) { sheet = null }
        ProjectSheet.ARTIFACTS -> ArtifactsSheet(actions.artifacts.orEmpty(), actions.onOpenArtifact) { sheet = null }
        null -> Unit
    }
    if (pickAgent) actions.onPickAgent?.let { pick ->
        AgentPickerSheet(AgentsState(agents = agents, loaded = true), assistantName, p.defaultAgentId,
            onPick = { a -> pick(a?.id) }, onManage = null, onDismiss = { pickAgent = false })
    }
}

private enum class ProjectSheet { CONTEXT, INSTRUCTIONS, MEMORY, ARTIFACTS }

// ── header and ⋮ menu ───────────────────────────────────────────────────────

@Composable
private fun ProjectTopBar(p: HistoryProject, a: ProjectPageActions, extras: List<ProjectMenuEntry>) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = a.onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), tint = c.t1) }
        Spacer(Modifier.weight(1f))
        val editable = !p.managed && !p.system
        val entries = buildList {
            a.onEdit?.let { add(ProjectMenuEntry(stringResource(Res.string.edit_project), null, it)) }
            if (editable) a.onConvert?.let { add(ProjectMenuEntry(stringResource(Res.string.convert_to_work_project), null, it)) }
            if (editable) a.onMerge?.let { add(ProjectMenuEntry(stringResource(Res.string.merge_into_project), null, it)) }
            a.onFiles?.let { add(ProjectMenuEntry(stringResource(Res.string.pf_project_files), null, it)) }
            a.onPin?.let { pin ->
                add(ProjectMenuEntry(stringResource(if (p.pinned) Res.string.project_page_unpin else Res.string.project_page_pin), null) { pin(!p.pinned) })
            }
            addAll(a.menuExtras)
            addAll(extras)
            if (!p.system) a.onDelete?.let { add(ProjectMenuEntry(stringResource(Res.string.delete_project), Icons.Rounded.Delete, it)) }
        }
        if (entries.isNotEmpty()) Box {
            IconButton(onClick = { open = true }) { Icon(Icons.Rounded.MoreVert, stringResource(Res.string.project_page_menu), tint = c.t1) }
            DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
                entries.forEach { e ->
                    DropdownMenuItem(
                        text = { Text(e.label) },
                        leadingIcon = e.icon?.let { icon -> { Icon(icon, null) } },
                        onClick = { open = false; e.onClick() },
                    )
                }
            }
        }
    }
}

// ── cards and rows ──────────────────────────────────────────────────────────

@Composable
private fun PageCard(modifier: Modifier, onClick: () -> Unit, content: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Surface(onClick = onClick, modifier = modifier, shape = RoundedCornerShape(Radii.tile), color = c.s1, border = BorderStroke(1.dp, c.line)) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.xs)) { content() }
    }
}

@Composable
private fun ContextCard(p: HistoryProject, a: ProjectPageActions, modifier: Modifier, onClick: () -> Unit) {
    val c = BrainTheme.colors
    PageCard(modifier, onClick) {
        Text(stringResource(Res.string.project_page_context), style = BrainType.cardTitle, color = c.t1)
        val n = p.knowledgeFolders.size
        Text(
            if (n == 0) stringResource(Res.string.project_page_context_empty)
            else pluralStringResource(Res.plurals.project_page_folders_count, n, n),
            style = BrainType.meta, color = c.t3, maxLines = 3, overflow = TextOverflow.Ellipsis,
        )
        if (n > 0) Text(p.knowledgeFolders.joinToString(", ") { it.name.ifBlank { it.path } }, style = BrainType.meta, color = c.t2,
            maxLines = 2, overflow = TextOverflow.Ellipsis)
        if (!p.system) a.onLinkFolder?.let { link ->
            TextButton(onClick = link, contentPadding = PaddingValues(0.dp)) { Text(stringResource(Res.string.pf_link_folder)) }
        }
    }
}

@Composable
private fun InstructionsCard(p: HistoryProject, modifier: Modifier, onClick: () -> Unit) {
    val c = BrainTheme.colors
    PageCard(modifier, onClick) {
        Text(stringResource(Res.string.project_page_instructions), style = BrainType.cardTitle, color = c.t1)
        Text(
            p.instructions.ifBlank { stringResource(Res.string.project_page_instructions_empty) },
            style = BrainType.meta, color = if (p.instructions.isBlank()) c.t3 else c.t2, maxLines = 4, overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun ProjectRow(title: String, subtitle: String?, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = Space.md),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.md),
    ) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (subtitle != null) Text(subtitle, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Icon(Icons.AutoMirrored.Rounded.KeyboardArrowRight, null, tint = c.t3)
    }
}

@Composable
private fun MemoryRow(m: ProjectMemoryState, modifier: Modifier, onClick: () -> Unit) {
    val items = m.items
    val title = stringResource(Res.string.project_page_memory) + if (items != null && items.isNotEmpty()) " · " + items.size else ""
    val first = items?.firstOrNull()?.memory?.lineSequence()?.firstOrNull()?.let(::plainPreview)
    ProjectRow(
        title,
        when {
            m.failed -> stringResource(Res.string.chat_error_generic)
            items == null -> "…"
            items.isEmpty() -> stringResource(Res.string.project_page_memory_empty)
            else -> first
        },
        modifier, onClick,
    )
}

// ── memory state ────────────────────────────────────────────────────────────

/** The memories of a project, loaded when its page opens and kept in step with edits made in the sheet. */
class ProjectMemoryState {
    var items by mutableStateOf<List<MemoryItem>?>(null)
    var failed by mutableStateOf(false)
    var readOnly by mutableStateOf(false)
}

@Composable
private fun rememberProjectMemory(p: HistoryProject, source: ProjectMemorySource?): ProjectMemoryState {
    val st = remember(p.id) { ProjectMemoryState() }
    LaunchedEffect(p.id, source) {
        if (source == null) return@LaunchedEffect
        st.failed = false
        try { st.items = source.list(p); st.readOnly = source.readOnly(p) } catch (e: CancellationException) { throw e } catch (e: Exception) { st.failed = true }
    }
    return st
}

// ── sheets ──────────────────────────────────────────────────────────────────

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun FullSheet(onDismiss: () -> Unit, content: @Composable androidx.compose.foundation.layout.ColumnScope.() -> Unit) {
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxWidth().fillMaxHeight(0.92f).padding(horizontal = Space.gutter, vertical = Space.sm)) { content() }
    }
}

@Composable
private fun SheetTitle(text: String) {
    Text(text, style = BrainType.cardTitle, color = BrainTheme.colors.t1, modifier = Modifier.padding(bottom = Space.md))
}

@Composable
private fun InstructionsSheet(current: String, onSave: ((String) -> Unit)?, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf(current) }
    val editable = onSave != null
    FullSheet(onDismiss) {
        SheetTitle(stringResource(Res.string.project_page_instructions))
        OutlinedTextField(
            text, { if (it.length <= PROJECT_INSTRUCTIONS_MAX) text = it },
            readOnly = !editable, modifier = Modifier.fillMaxWidth().weight(1f),
            placeholder = { Text(stringResource(Res.string.project_page_instructions_empty)) },
            supportingText = { Text(stringResource(Res.string.project_page_instructions_help)) },
        )
        Row(Modifier.fillMaxWidth().padding(top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.project_page_characters, text.length, PROJECT_INSTRUCTIONS_MAX), style = BrainType.meta, color = c.t3, modifier = Modifier.weight(1f))
            TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) }
            if (editable) TextButton(onClick = { onSave?.invoke(text.trim()); onDismiss() }, enabled = text.trim() != current.trim()) {
                Text(stringResource(Res.string.save))
            }
        }
    }
}

@Composable
private fun MemorySheet(p: HistoryProject, source: ProjectMemorySource, st: ProjectMemoryState, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    var editing by remember { mutableStateOf<String?>(null) }
    var draft by remember { mutableStateOf("") }
    var deleting by remember { mutableStateOf<MemoryItem?>(null) }
    var failed by remember { mutableStateOf(false) }
    FullSheet(onDismiss) {
        SheetTitle(stringResource(Res.string.project_page_memory))
        if (failed || st.failed) Text(stringResource(Res.string.chat_error_generic), color = c.rose, style = BrainType.bodySmall)
        val list = st.items
        when {
            list == null && !st.failed -> Text("…", color = c.t3)
            list.isNullOrEmpty() -> Text(stringResource(Res.string.project_page_memory_empty), color = c.t3, style = BrainType.bodySmall)
            else -> LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                items(list, key = { it.id }) { m ->
                    if (editing == m.id) Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                        OutlinedTextField(draft, { draft = it }, modifier = Modifier.fillMaxWidth(), minLines = 2)
                        Row(horizontalArrangement = Arrangement.End, modifier = Modifier.fillMaxWidth()) {
                            TextButton(onClick = { editing = null }) { Text(stringResource(Res.string.cancel)) }
                            TextButton(enabled = draft.isNotBlank(), onClick = {
                                val text = draft.trim()
                                editing = null
                                scope.launch {
                                    try {
                                        source.update(p, m.id, text)
                                        st.items = st.items?.map { if (it.id == m.id) it.copy(memory = text) else it }
                                    } catch (e: CancellationException) { throw e } catch (e: Exception) { failed = true }
                                }
                            }) { Text(stringResource(Res.string.save)) }
                        }
                    } else Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            m.memory, style = BrainType.body, color = c.t1,
                            modifier = (if (st.readOnly) Modifier else Modifier.clickable { editing = m.id; draft = m.memory })
                                .weight(1f).padding(vertical = Space.sm),
                        )
                        if (!st.readOnly) IconButton(onClick = { deleting = m }) { Icon(Icons.Rounded.Delete, stringResource(Res.string.delete), tint = c.t3) }
                    }
                }
            }
        }
    }
    deleting?.let { m ->
        ConfirmDialog(
            title = stringResource(Res.string.project_page_memory_delete),
            text = m.memory.take(200),
            confirm = stringResource(Res.string.delete),
            onDismiss = { deleting = null },
        ) {
            scope.launch {
                try {
                    source.delete(p, m.id)
                    st.items = st.items?.filterNot { it.id == m.id }
                } catch (e: CancellationException) { throw e } catch (e: Exception) { failed = true }
            }
        }
    }
}

@Composable
private fun ContextSheet(p: HistoryProject, a: ProjectPageActions, body: (@Composable () -> Unit)?, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    FullSheet(onDismiss) {
        SheetTitle(stringResource(Res.string.project_page_context))
        LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            if (body != null) item("body") { body() }
            else {
                if (p.knowledgeFolders.isEmpty()) item("empty") {
                    Text(stringResource(Res.string.project_page_context_empty), color = c.t3, style = BrainType.bodySmall)
                }
                items(p.knowledgeFolders, key = { it.provider + it.path }) { f ->
                    Column {
                        Text(f.name.ifBlank { f.path }, style = BrainType.body, color = c.t1)
                        Text(f.path, style = BrainType.meta, color = c.t3)
                    }
                }
                if (!p.system) a.onLinkFolder?.let { link -> item("link") { TextButton(onClick = link) { Text(stringResource(Res.string.pf_link_folder)) } } }
            }
        }
    }
}

@Composable
private fun ArtifactsSheet(list: List<ArtifactSummary>, onOpen: (ArtifactSummary) -> Unit, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    FullSheet(onDismiss) {
        SheetTitle(stringResource(Res.string.project_page_artifacts))
        if (list.isEmpty()) Text(stringResource(Res.string.project_page_artifacts_empty), color = c.t3, style = BrainType.bodySmall)
        else LazyColumn(Modifier.fillMaxWidth()) {
            items(list, key = { it.id }) { a ->
                val sub = listOfNotNull(a.type.ifBlank { null }, relativeTime(a.updatedAt), a.conversationTitle?.takeIf { it.isNotBlank() }).joinToString(" · ")
                ProjectRow(a.title.ifBlank { a.type }, sub) { onDismiss(); onOpen(a) }
            }
        }
    }
}

/** The artifacts of the chats listed on a project page, from the library already loaded (the server lists newest first). */
fun projectArtifacts(library: List<ArtifactSummary>, chatIds: Set<String>): List<ArtifactSummary> =
    library.filter { it.conversationId != null && it.conversationId in chatIds }

/**
 * One row of the list of projects and of chat folders: icon, name, a line of detail and the date of the last
 * activity. Both lists use it, so they look like one. A long press opens a menu with Pin / Unpin when [onPin] is set.
 */
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
fun ProjectListRow(p: HistoryProject, detail: String?, onPin: ((Boolean) -> Unit)? = null, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    var menu by remember { mutableStateOf(false) }
    Box {
        Row(
            Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
                .combinedClickable(onClick = onClick, onLongClick = if (onPin != null) ({ menu = true }) else null)
                .padding(horizontal = Space.lg, vertical = 14.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            ProjectBadge(p, 44)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(p.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (detail != null) Text(detail, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
            p.updatedAt?.let { relativeTime(it) }?.let { Text(it, style = BrainType.meta, color = c.t3) }
        }
        if (onPin != null) DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            DropdownMenuItem(
                text = { Text(stringResource(if (p.pinned) Res.string.project_page_unpin else Res.string.project_page_pin)) },
                onClick = { menu = false; onPin(!p.pinned) },
            )
        }
    }
}

/** The projects that match [query] (name or description, case-insensitive); a blank query keeps all. */
fun filterProjects(list: List<HistoryProject>, query: String): List<HistoryProject> {
    val q = query.trim().lowercase()
    return if (q.isEmpty()) list else list.filter { it.name.lowercase().contains(q) || it.description.lowercase().contains(q) }
}

/** «Search projects» field of the projects list. */
@Composable
fun ProjectSearchField(query: String, onChange: (String) -> Unit, modifier: Modifier = Modifier) {
    OutlinedTextField(
        query, onChange, singleLine = true, modifier = modifier.fillMaxWidth(),
        placeholder = { Text(stringResource(Res.string.projects_search)) },
        shape = RoundedCornerShape(Radii.field),
    )
}

/** The «Pinned» header of the list and, when nothing is pinned yet (and no search), the hint that says how. */
@Composable
fun PinnedHeader(empty: Boolean) {
    Column {
        Overline(stringResource(Res.string.projects_pinned), Modifier.padding(top = 8.dp, bottom = 4.dp))
        if (empty) Text(stringResource(Res.string.projects_pinned_empty), style = BrainType.bodySmall, color = BrainTheme.colors.t3)
    }
}
