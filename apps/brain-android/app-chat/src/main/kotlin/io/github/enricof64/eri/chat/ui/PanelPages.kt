package io.github.enricof64.eri.chat.ui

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
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.artifacts.ArtifactLibraryState
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.shared.history.ArtifactSummary
import io.github.enricof64.eri.shared.history.ArtifactType
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.ui.theme.Space

/**
 * Top of a page of the drawer (redesign v1): a 52 dp row with ← and the
 * page's action, then the large title (30/600) and a line of [subtitle] (t2).
 * [large] false = a compact bar with the title in the row (a Code session).
 */
@Composable
fun PageTopBar(
    title: String,
    onBack: () -> Unit,
    subtitle: String? = null,
    large: Boolean = true,
    action: (@Composable () -> Unit)? = null,
) {
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            ChatIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(R.string.back), onBack)
            if (large) Spacer(Modifier.weight(1f))
            else Text(title, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = 16.sp), color = c.t1, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f).padding(start = Space.xs))
            action?.invoke()
        }
        if (large) Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = io.github.enricof64.eri.ui.theme.BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            subtitle?.let { Text(it, style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall.copy(fontSize = 13.5.sp, lineHeight = 19.6.sp), color = c.t2) }
        }
    }
}

class ProjectsPageActions(
    val onClose: () -> Unit,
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
    /** Work Project UI state and actions (SPEC §98); null = work projects not offered. */
    val work: io.github.enricof64.eri.chat.projects.WorkProjectUi? = null,
    val workActions: io.github.enricof64.eri.chat.ui.WorkProjectActions? = null,
    /** Called when a work project is opened so the host can set up the work VM. */
    val onOpenWork: ((HistoryProject) -> Unit)? = null,
    /** Convert folder to work project; null = not offered. */
    val onConvert: ((HistoryProject) -> Unit)? = null,
    /** Merge folder into a work project; null = not offered. */
    val onMerge: ((HistoryProject) -> Unit)? = null,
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
            PageTopBar(stringResource(R.string.nav_projects), actions.onClose, subtitle = stringResource(R.string.projects_sub)) {
                ChatIconButton(Icons.Rounded.Add, stringResource(R.string.new_project), { actions.onEdit(null) })
            }
            if (state.projects.isEmpty() && actions.workSpaces.isEmpty()) {
                EmptyPage(Icons.Rounded.Description, stringResource(R.string.projects_empty))
                return@Column
            }
            LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
              // SPEC §98: split into work projects and personal folders
              val (workProjects, personalProjects) = io.github.enricof64.eri.chat.projects.WorkProjectModel.split(state.projects)

              // an older server: work projects whose chat folder does not exist yet (SPEC §95.8)
              val withFolder = workProjects.mapNotNull { it.brainProjectId }.toSet()
              val bare = actions.workProjectsWithoutChats.flatMap { (sid, list) ->
                  list.filter { it.first !in withFolder }.map { Triple(sid, it.first, it.second) }
              }
              // «Progetti di lavoro»: ERI Work's projects, each with its chat folder
              if (workProjects.isNotEmpty() || bare.isNotEmpty()) {
                  item("work-header") {
                      Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                          io.github.enricof64.eri.ui.components.Overline(stringResource(R.string.projects_section_work), Modifier.weight(1f))
                          val only = actions.workSpaces.singleOrNull()
                          if (only != null) actions.onNewWorkProject?.let { add ->
                              ChatIconButton(Icons.Rounded.Add, stringResource(R.string.space_new_project_in, only.second), { add(only.first) })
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
                          Text(stringResource(R.string.space_project_no_chats), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3)
                      }
                  }
                  items(workProjects, key = { it.id }) { p ->
                      val agent = agents.firstOrNull { it.id == p.defaultAgentId }
                      val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
                      val shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp)
                      Row(
                          Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).clickable { actions.onSelect(p.id) }
                              .padding(horizontal = 16.dp, vertical = 14.dp),
                          verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
                      ) {
                          ProjectBadge(p, 44)
                          Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                              Text(p.name, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = 15.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                              val sub = listOfNotNull(p.description.ifBlank { null }, actions.spaceName?.invoke(p))
                              if (sub.isNotEmpty()) Text(sub.joinToString(" · "), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3,
                                  maxLines = 2, overflow = TextOverflow.Ellipsis)
                          }
                          p.conversationCount?.takeIf { it > 0 }?.let { n ->
                              Text("$n ${stringResource(R.string.project_chats).lowercase()}", style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = 11.5.sp), color = c.t2)
                          }
                      }
                  }
              }

              // Personal folders section
              if (personalProjects.isNotEmpty()) {
                  item("personal-header") {
                      Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                          io.github.enricof64.eri.ui.components.Overline(stringResource(R.string.projects_section_mine), Modifier.weight(1f))
                      }
                  }
                  items(personalProjects, key = { it.id }) { p ->
                      val agent = agents.firstOrNull { it.id == p.defaultAgentId }
                      val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
                      val shape = androidx.compose.foundation.shape.RoundedCornerShape(20.dp)
                      Row(
                          Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).clickable { actions.onSelect(p.id) }
                              .padding(horizontal = 16.dp, vertical = 14.dp),
                          verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
                      ) {
                          ProjectBadge(p, 44)
                          Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                              Text(p.name, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = 15.sp), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                              val sub = listOfNotNull(p.description.ifBlank { null }, agent?.name)
                              if (sub.isNotEmpty()) Text(sub.joinToString(" · "), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3,
                                  maxLines = 2, overflow = TextOverflow.Ellipsis)
                          }
                          p.conversationCount?.takeIf { it > 0 }?.let { n ->
                              Text("$n ${stringResource(R.string.project_chats).lowercase()}", style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = 11.5.sp), color = c.t2)
                          }
                      }
                  }
              }

            }
        } else {
            // Show work project or personal folder detail
            val isWorkProject = open.managed || (open.spaceId != null && open.brainProjectId != null)
            if (isWorkProject && actions.work != null && actions.workActions != null) {
                androidx.compose.runtime.LaunchedEffect(open.id) { actions.onOpenWork?.invoke(open) }
                WorkProjectPage(open, actions.work, actions.workActions) {
                    val rows = state.pinned + state.items
                    items(rows, key = { it.id }) { c -> ConversationRow(c, c.id == selectedId, state, actions.conversation) }
                    if (state.loading) item("loading") { Loading() }
                    else if (rows.isEmpty()) item("empty") {
                        Text(stringResource(R.string.project_no_chats), style = MaterialTheme.typography.bodyMedium,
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
    PageTopBar(p.name, { actions.onSelect(null) }, subtitle = p.description.ifBlank { null }) {
        ChatIconButton(Icons.Rounded.Edit, stringResource(R.string.edit_project), { actions.onEdit(p) })
    }
    val agent = agents.firstOrNull { it.id == p.defaultAgentId }
    LazyColumn(contentPadding = PaddingValues(bottom = Space.xl)) {
        item("head") {
            Column(Modifier.fillMaxWidth().padding(horizontal = Space.lg, vertical = Space.sm)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    ProjectBadge(p, 44)
                    Spacer(Modifier.width(Space.md))
                    Column(Modifier.weight(1f)) {
                        Text(
                            stringResource(R.string.project_default_agent) + ": " +
                                (agent?.name ?: assistantName),
                            style = MaterialTheme.typography.labelMedium, color = io.github.enricof64.eri.ui.theme.BrainTheme.colors.t2,
                        )
                        if (p.instructions.isNotBlank()) Text(stringResource(R.string.has_instructions), style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                Spacer(Modifier.height(Space.md))
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    io.github.enricof64.eri.ui.components.BrainButton(stringResource(R.string.project_new_chat), onClick = { actions.onNewChat(p) },
                        icon = Icons.Rounded.Add, height = 40.dp)
                    if (p.knowledgeFolders.isNotEmpty() && actions.folders == null) actions.onFiles?.let { open ->
                        io.github.enricof64.eri.ui.components.BrainButton(stringResource(R.string.pf_project_files), onClick = { open(p) }, filled = false,
                            icon = Icons.Rounded.FolderOpen, height = 40.dp)
                    }
                    if (!p.managed && !p.system && actions.onConvert != null) {
                        io.github.enricof64.eri.ui.components.BrainButton(stringResource(R.string.convert_to_work_project), onClick = { actions.onConvert(p) },
                            filled = false, height = 40.dp)
                    }
                    if (!p.managed && !p.system && actions.onMerge != null) {
                        io.github.enricof64.eri.ui.components.BrainButton(stringResource(R.string.merge_into_project), onClick = { actions.onMerge(p) },
                            filled = false, height = 40.dp)
                    }
                }
            }
        }
        if (!p.system) actions.folders?.let { fa ->
            item("folders") {
                // the first level of the selected folder, reloaded when the project's folders change
                androidx.compose.runtime.LaunchedEffect(p.id, p.knowledgeFolders) {
                    if (p.knowledgeFolders.isNotEmpty()) fa.onShow(p, (fa.panel?.folder ?: 0).coerceAtMost(p.knowledgeFolders.lastIndex))
                }
                val panel = fa.panel?.takeIf { it.scope == io.github.enricof64.eri.shared.history.FolderScope.project(p.id) }
                ProjectFoldersPanel(
                    folders = p.knowledgeFolders, panel = panel,
                    onLink = { fa.onLink(p) }, onRemove = { f -> fa.onRemove(p, f) },
                    onFolder = { i -> fa.onShow(p, i) }, onEntry = { i, e -> fa.onEntry(p, i, e) }, onAll = { i -> fa.onAll(p, i) },
                    modifier = Modifier.padding(horizontal = Space.lg, vertical = Space.sm),
                )
            }
        }
        item("chats-head") { SectionLabel(stringResource(R.string.project_chats)) }
        val rows = state.pinned + state.items
        items(rows, key = { it.id }) { c -> ConversationRow(c, c.id == selectedId, state, actions.conversation) }
        when {
            state.loading -> item("loading") { Loading() }
            rows.isEmpty() -> item("empty") {
                Text(stringResource(R.string.project_no_chats), style = MaterialTheme.typography.bodyMedium,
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
        PageTopBar(stringResource(R.string.nav_artifacts), onClose, subtitle = stringResource(R.string.artifacts_sub))
        when {
            state.loading && state.items.isEmpty() -> Loading()
            state.error != null && state.items.isEmpty() -> ErrorBox(state.error, onRefresh)
            state.items.isEmpty() -> EmptyPage(Icons.Rounded.Description, stringResource(R.string.artifacts_empty))
            else -> LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                items(state.items, key = { it.id }) { a ->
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
                        io.github.enricof64.eri.ui.components.BrainButton(stringResource(R.string.artifacts_more), onClick = onMore, enabled = !state.loadingMore, filled = false)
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
    ArtifactType.MARKDOWN, null -> Icons.Rounded.Description
}

/** «Account / Profilo»: the section shared with ERI Note (core:onboarding), in a page of the panel. */
@Composable
fun AccountPage(onClose: () -> Unit, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    Column(modifier.fillMaxSize().background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg)) {
        PageTopBar(stringResource(R.string.account_page), onClose)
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
