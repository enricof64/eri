// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.chat.UniqueKeys
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.BarChart
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.AccountTree
import androidx.compose.material.icons.rounded.Language
import androidx.compose.material.icons.rounded.PictureAsPdf
import androidx.compose.material.icons.rounded.Slideshow
import androidx.compose.material.icons.rounded.TableChart
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.artifacts.ArtifactLibraryState
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class ProjectsPageActions(
    val onClose: () -> Unit,
    /** The «Wiki · N» row of a project page (SPEC §809.3); null = not offered. */
    val hub: ProjectHubSource? = null,
    /** null = back to the list. */
    val onSelect: (String?) -> Unit,
    val onNewChat: (HistoryProject) -> Unit,
    val onEdit: (HistoryProject?) -> Unit,
    val conversation: HistoryPaneActions,
    /** «File del progetto» (SPEC §21.7) of a project with linked folders; null = not offered. */
    val onFiles: ((HistoryProject) -> Unit)? = null,
    /** «Cartelle e file» at the top of a project (SPEC §21.7); null = not offered. */
    val folders: ProjectFolderPanelActions? = null,
    /** SPEC §78: the space of a folder (null = personal); null = one list as before. */
    val spaceName: ((HistoryProject) -> String?)? = null,
    val personalName: String? = null,
    /** SPEC §78: «+» of a work space's group: a project of that space. */
    val onNewWorkProject: ((spaceId: String) -> Unit)? = null,
    /** The person's work spaces (id, name), so an empty one still has its group. */
    val workSpaces: List<Pair<String, String>> = emptyList(),
    /** Work projects with no chat yet (space id → (project id, name)); a tap starts their first chat. */
    val workProjectsWithoutChats: Map<String, List<Pair<String, String>>> = emptyMap(),
    val onStartWorkProject: (spaceId: String, projectId: String, name: String) -> Unit = { _, _, _ -> },
    /** Work Project actions (SPEC §98); null = work projects not offered. */
    val workActions: io.github.enricof64.eri.chat.ui.WorkProjectActions? = null,
    /** Convert folder to work project; null = not offered. */
    val onConvert: ((HistoryProject) -> Unit)? = null,
    /** Merge folder into a work project; null = not offered. */
    val onMerge: ((HistoryProject) -> Unit)? = null,
    /** Deletes the project (its chats are kept); null = not offered. */
    val onDelete: ((HistoryProject) -> Unit)? = null,
    /** Pins / unpins a project for the person (long press on a row, ⋮ of the page); null = not offered. */
    val onPin: ((HistoryProject, Boolean) -> Unit)? = null,
    /** Shared chat folders (SPEC §805): invitations on the list, «Share…» / chip / sheet on a project page; null = not offered. */
    val sharing: ProjectSharing? = null,
    val myUserId: String = "",
    /** Saves the custom instructions edited in place on the project page. */
    val onSaveInstructions: ((HistoryProject, String) -> Unit)? = null,
    /** Default agent picked from the chip under the title (null id = the plain assistant). */
    val onPickAgent: ((HistoryProject, String?) -> Unit)? = null,
    /** The project's memory (read, edit, forget); null = not offered. */
    val memory: ProjectMemorySource? = null,
    /** Every artifact already loaded in the library; the page keeps those of its own chats. null = not offered. */
    val libraryArtifacts: List<ArtifactSummary>? = null,
    val onOpenArtifact: (ArtifactSummary) -> Unit = {},
    /** Extra entries of the project page's ⋮ menu (where a future «Share» goes). */
    val menuExtras: List<ProjectMenuEntry> = emptyList(),
)

/** The «Cartelle e file» section of a project: its state and what it can ask for. */
class ProjectFolderPanelActions(
    val panel: io.github.enricof64.eri.chat.projects.FolderPanelUi?,
    val onShow: (HistoryProject, Int) -> Unit,
    val onLink: (HistoryProject) -> Unit,
    val onRemove: (HistoryProject, io.github.enricof64.eri.shared.history.KnowledgeFolder) -> Unit,
    val onEntry: (HistoryProject, Int, io.github.enricof64.eri.shared.history.ProjectFileEntry) -> Unit,
    val onAll: (HistoryProject, Int) -> Unit,
)

/**
 * "Projects": the list, and one project with its chats, its default agent and
 * a "New chat" pill. Which project is open is the side panel's project filter
 * ([HistoryState.filter]), so its chats come from the same paged list.
 */
@Composable
fun ProjectsPage(state: HistoryState, agents: List<ChatAgent>, assistantName: String, selectedId: String?,
                 actions: ProjectsPageActions, modifier: Modifier = Modifier) {
    val open = state.projects.firstOrNull { it.id == state.filter.projectId }
    Column(modifier.fillMaxSize().background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg)) {
        if (open == null) {
            PageTopBar(stringResource(Res.string.nav_projects), actions.onClose, subtitle = stringResource(Res.string.projects_sub)) {
                ChatIconButton(Icons.Rounded.Add, stringResource(Res.string.new_project), { actions.onEdit(null) })
            }
            if (state.projects.isEmpty() && actions.workSpaces.isEmpty()) {
                SharedInvitationsList(actions.sharing)
                EmptyPage(Icons.Rounded.Description, stringResource(Res.string.projects_empty))
                return@Column
            }
            var query by androidx.compose.runtime.remember { mutableStateOf("") }
            ProjectSearchField(query, { query = it }, Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
            LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
              item("invitations") { Column(verticalArrangement = Arrangement.spacedBy(10.dp)) { SharedInvitationsList(actions.sharing) } }
              val searching = query.isNotBlank()
              val matching = filterProjects(UniqueKeys.unique(state.projects, "projects.page") { it.id }, query)
              // «Pinned» first (any kind), then «All»: the rest
              val pinned = matching.filter { it.pinned }
              if (!searching || pinned.isNotEmpty()) {
                  item("pinned-header") { PinnedHeader(empty = pinned.isEmpty()) }
                  items(pinned, key = { "pin-" + it.id }) { p ->
                      ProjectListRow(p, listOfNotNull(p.description.ifBlank { null }, actions.spaceName?.invoke(p)).joinToString(" · ").ifBlank { null },
                          onPin = actions.onPin?.let { f -> { on: Boolean -> f(p, on) } }) { actions.onSelect(p.id) }
                  }
              }
              if (searching && matching.isEmpty()) item("no-match") {
                  Text(stringResource(Res.string.projects_no_match), style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall,
                      color = io.github.enricof64.eri.ui.theme.BrainTheme.colors.t3)
              }
              item("all-header") { io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.projects_all), Modifier.padding(top = 8.dp)) }
              // SPEC §130: one list — split into Brain projects (any space, incl. personal) and plain folders
              val (workProjects, personalProjects) = io.github.enricof64.eri.chat.projects.WorkProjectModel.split(matching.filterNot { it.pinned })

              // an older server: work projects whose chat folder does not exist yet (SPEC §95.8)
              val withFolder = workProjects.mapNotNull { it.brainProjectId }.toSet()
              val bare = actions.workProjectsWithoutChats.flatMap { (sid, list) ->
                  list.filter { it.first !in withFolder }.map { Triple(sid, it.first, it.second) }
              }
              // «Progetti»: every Brain project with a chat folder, managed or personal
              if (workProjects.isNotEmpty() || bare.isNotEmpty()) {
                  item("work-header") {
                      Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                          io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.projects_section_work), Modifier.weight(1f))
                          val only = actions.workSpaces.singleOrNull()
                          if (only != null) actions.onNewWorkProject?.let { add ->
                              ChatIconButton(Icons.Rounded.Add, stringResource(Res.string.space_new_project_in, only.second), { add(only.first) })
                          }
                      }
                  }
                  items(bare, key = { "bare-" + it.second }) { (sid, pid, name) ->
                      val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
                      val shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp)
                      Row(
                          Modifier.fillMaxWidth().clip(shape).border(1.dp, c.line, shape).clickable { actions.onStartWorkProject(sid, pid, name) }
                              .padding(horizontal = 16.dp, vertical = 14.dp),
                          verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
                      ) {
                          Text(name, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = 15.sp), color = c.t1, modifier = Modifier.weight(1f),
                              maxLines = 1, overflow = TextOverflow.Ellipsis)
                          Text(stringResource(Res.string.space_project_no_chats), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3)
                      }
                  }
                  items(workProjects, key = { it.id }) { p ->
                      ProjectListRow(p, listOfNotNull(p.description.ifBlank { null }, actions.spaceName?.invoke(p)).joinToString(" · ").ifBlank { null },
                          onPin = actions.onPin?.let { f -> { on: Boolean -> f(p, on) } }) { actions.onSelect(p.id) }
                  }
              }

              // Personal folders section
              if (personalProjects.isNotEmpty()) {
                  item("personal-header") {
                      Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                          io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.projects_section_mine), Modifier.weight(1f))
                      }
                  }
                  items(personalProjects, key = { it.id }) { p ->
                      val agent = agents.firstOrNull { it.id == p.defaultAgentId }
                      ProjectListRow(p, listOfNotNull(p.description.ifBlank { null }, agent?.name).joinToString(" · ").ifBlank { null },
                          onPin = actions.onPin?.let { f -> { on: Boolean -> f(p, on) } }) { actions.onSelect(p.id) }
                  }
              }

            }
        } else {
            // Show work project or personal folder detail
            val isWorkProject = open.managed || (open.spaceId != null && open.brainProjectId != null)
            if (isWorkProject && actions.workActions != null) {
                WorkProjectPage(open, actions.workActions) {
                    val rows = UniqueKeys.unique(state.pinned + state.items, "projects.work.chats") { it.id }
                    items(rows, key = { it.id }) { c -> ConversationRow(c, c.id == selectedId, state, actions.conversation) }
                    if (state.loading) item("loading") { Loading() }
                    else if (rows.isEmpty()) item("empty") {
                        Text(stringResource(Res.string.project_no_chats), style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            } else {
                ProjectDetail(open, state, agents, assistantName, selectedId, actions)
            }
        }
    }
}

@Composable
private fun ProjectDetail(p: HistoryProject, state: HistoryState, agents: List<ChatAgent>, assistantName: String,
                          selectedId: String?, actions: ProjectsPageActions) {
    val rows = UniqueKeys.unique(state.pinned + state.items, "projects.folder.chats") { it.id }
    val fa = actions.folders.takeIf { !p.system }
    if (fa != null) {
        // the first level of the selected folder, reloaded when the project's folders change
        androidx.compose.runtime.LaunchedEffect(p.id, p.knowledgeFolders) {
            if (p.knowledgeFolders.isNotEmpty()) fa.onShow(p, (fa.panel?.folder ?: 0).coerceAtMost(p.knowledgeFolders.lastIndex))
        }
    }
    val chatIds = rows.mapTo(HashSet()) { it.id }
    val page = ProjectPageActions(
        onBack = { actions.onSelect(null) },
        onNewChat = { actions.onNewChat(p) },
        onEdit = { actions.onEdit(p) },
        onDelete = actions.onDelete?.let { del -> { del(p) } },
        onConvert = actions.onConvert?.let { f -> { f(p) } },
        onMerge = actions.onMerge?.let { f -> { f(p) } },
        onFiles = if (p.knowledgeFolders.isNotEmpty() && fa == null) actions.onFiles?.let { f -> { f(p) } } else null,
        onSaveInstructions = if (p.system || p.managed) null else actions.onSaveInstructions?.let { f -> { text: String -> f(p, text) } },
        onPickAgent = if (p.system) null else actions.onPickAgent?.let { f -> { id: String? -> f(p, id) } },
        onLinkFolder = fa?.let { f -> { f.onLink(p) } },
        memory = actions.memory,
        hub = actions.hub,
        chatCount = rows.size,
        artifacts = actions.libraryArtifacts?.let { projectArtifacts(it, chatIds) },
        onOpenArtifact = actions.onOpenArtifact,
        menuExtras = actions.menuExtras,
        onPin = actions.onPin?.let { f -> { on: Boolean -> f(p, on) } },
        sharing = actions.sharing, myUserId = actions.myUserId,
    )
    ProjectPageLayout(
        p, agents, assistantName, page,
        context = fa?.let { f ->
            {
                val panel = f.panel?.takeIf { it.scope == io.github.enricof64.eri.shared.history.FolderScope.project(p.id) }
                ProjectFoldersPanel(
                    folders = p.knowledgeFolders, panel = panel,
                    onLink = { f.onLink(p) }, onRemove = { k -> f.onRemove(p, k) },
                    onFolder = { i -> f.onShow(p, i) }, onEntry = { i, e -> f.onEntry(p, i, e) }, onAll = { i -> f.onAll(p, i) },
                )
            }
        },
    ) {
        items(rows, key = { it.id }) { c -> ConversationRow(c, c.id == selectedId, state, actions.conversation) }
        when {
            state.loading -> item("loading") { Loading() }
            rows.isEmpty() -> item("empty") {
                Text(stringResource(Res.string.project_no_chats), style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(Space.lg))
            }
        }
    }
}

/** "Artifacts": everything the assistant made, across conversations. */
@Composable
fun ArtifactsPage(state: ArtifactLibraryState, onClose: () -> Unit, onRefresh: () -> Unit, onMore: () -> Unit,
                  onOpen: (ArtifactSummary) -> Unit, modifier: Modifier = Modifier) {
    LaunchedEffect(Unit) { onRefresh() }
    Column(modifier.fillMaxSize().background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg)) {
        PageTopBar(stringResource(Res.string.nav_artifacts), onClose, subtitle = stringResource(Res.string.artifacts_sub))
        when {
            state.loading && state.items.isEmpty() -> Loading()
            state.error != null && state.items.isEmpty() -> ErrorBox(state.error, onRefresh)
            state.items.isEmpty() -> EmptyPage(Icons.Rounded.Description, stringResource(Res.string.artifacts_empty))
            else -> LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                items(UniqueKeys.unique(state.items, "artifacts.page") { it.id }, key = { it.id }) { a ->
                    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
                    val shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp)
                    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).clickable { onOpen(a) }) {
                        // the preview strip: the artifact's kind (a live render would need the viewer's WebView)
                        Box(Modifier.fillMaxWidth().height(96.dp).background(c.s2).padding(horizontal = 16.dp, vertical = 14.dp)) {
                            Icon(artifactIcon(a.type), null, Modifier.size(34.dp).align(Alignment.Center), tint = c.t3)
                            io.github.enricof64.eri.ui.components.Overline(a.type, Modifier.align(Alignment.BottomStart))
                            if (a.latestVersion > 1) Text("v${a.latestVersion}", style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = 11.sp),
                                color = c.t3, modifier = Modifier.align(Alignment.BottomEnd))
                        }
                        Row(Modifier.padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 14.dp), verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Icon(artifactIcon(a.type), null, Modifier.size(20.dp), tint = c.t2)
                            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                Text(a.title.ifBlank { a.type }, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                                val sub = listOfNotNull(a.conversationTitle?.takeIf { it.isNotBlank() }, relativeTime(a.updatedAt))
                                Text(sub.joinToString(" · "), style = io.github.enricof64.eri.ui.theme.BrainType.meta.copy(fontSize = 12.sp), color = c.t3,
                                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                            }
                        }
                    }
                }
                if (state.nextBefore != null) item("more") {
                    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                        io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.artifacts_more), onClick = onMore, enabled = !state.loadingMore, filled = false)
                    }
                }
            }
        }
    }
}

private fun artifactIcon(type: String): ImageVector = when (ArtifactType.fromWire(type)) {
    ArtifactType.HTML -> Icons.Rounded.Language
    ArtifactType.SVG -> Icons.Rounded.Image
    ArtifactType.MERMAID -> Icons.Rounded.AccountTree
    ArtifactType.CHART -> Icons.Rounded.BarChart
    ArtifactType.CODE -> Icons.Rounded.Code
    ArtifactType.PDF -> Icons.Rounded.PictureAsPdf
    ArtifactType.XLSX -> Icons.Rounded.TableChart
    ArtifactType.PPTX -> Icons.Rounded.Slideshow
    ArtifactType.DOCX, ArtifactType.MARKDOWN, null -> Icons.Rounded.Description
}

/** «Account / Profilo»: the section shared with ERI Note (core:onboarding), in a page of the panel. */
@Composable
fun AccountPage(onClose: () -> Unit, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Column(modifier.fillMaxSize().background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg)) {
        PageTopBar(stringResource(Res.string.account_page), onClose)
        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(Space.lg)) { content() }
    }
}

@Composable
private fun EmptyPage(icon: ImageVector, text: String) {
    Column(Modifier.fillMaxWidth().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally) {
        Icon(icon, null, Modifier.size(40.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(Space.md))
        Text(text, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
