// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.relativeAge
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_error_generic
import io.github.enricof64.eri.chatui.resources.chat_untitled
import io.github.enricof64.eri.chatui.resources.projects_all
import io.github.enricof64.eri.chatui.resources.shared_invitation_gone
import io.github.enricof64.eri.chatui.resources.projects_no_match
import io.github.enricof64.eri.chatui.resources.chat_reply_assistant
import io.github.enricof64.eri.chatui.resources.panel_nav_projects
import io.github.enricof64.eri.chatui.resources.panel_project_chats
import io.github.enricof64.eri.chatui.resources.panel_project_default_agent
import io.github.enricof64.eri.chatui.resources.panel_project_folders
import io.github.enricof64.eri.chatui.resources.panel_project_new_chat
import io.github.enricof64.eri.chatui.resources.panel_project_no_chats
import io.github.enricof64.eri.chatui.resources.panel_projects_chats_count
import io.github.enricof64.eri.chatui.resources.panel_projects_empty
import io.github.enricof64.eri.chatui.resources.panel_projects_sub
import io.github.enricof64.eri.chatui.resources.panel_work
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.ProjectPatch
import io.github.enricof64.eri.chat.ui.ProjectPageActions
import io.github.enricof64.eri.chat.ui.ProjectSharing
import io.github.enricof64.eri.chat.ui.ProjectPageLayout
import io.github.enricof64.eri.chat.ui.SectionsProjectMemory
import io.github.enricof64.eri.wiki.WikiApi
import androidx.compose.runtime.collectAsState
import io.github.enricof64.eri.chatui.ChatHost
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Projects»: ONE list of every project of the person (SPEC §290), a project of a work space carrying a small «Work»
 * marker. A project shows its default agent, its linked folders and its chats, and starts a new chat with that agent.
 */
class ProjectsArea : PanelArea {
    override val id: String get() = PanelRegistry.PROJECTS
    override val icon: ImageVector get() = ProjectsIcon

    /** The open project; kept here so coming back from a chat lands on it again. */
    private var selected by mutableStateOf<HistoryProject?>(null)

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_projects)

    @Composable
    override fun Page(ctx: PanelContext) {
        // SPEC §809.5: `eri-chat://project/<id>` → this project's page (the list is read once to find the folder of that project)
        val request = ctx.controller.panelRequest.collectAsState().value
        androidx.compose.runtime.LaunchedEffect(request) {
            val id = request?.takeIf { it.startsWith(ChatHost.PANEL_PROJECT) }?.removePrefix(ChatHost.PANEL_PROJECT) ?: return@LaunchedEffect
            val p = try { ctx.backend.projects().firstOrNull { it.brainProjectId == id } } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            ctx.controller.consumePanelRequest()
            if (p != null) selected = p
        }
        // SPEC §832: `projects:<invites|open>:<folder id>` → the invitations at the top, or that folder when the person is a member
        var invitationGone by androidx.compose.runtime.remember { mutableStateOf(false) }
        androidx.compose.runtime.LaunchedEffect(request) {
            val req = request?.takeIf { it.startsWith(ChatHost.PANEL_PROJECTS) }?.removePrefix(ChatHost.PANEL_PROJECTS) ?: return@LaunchedEffect
            ctx.controller.consumePanelRequest()
            invitationGone = false
            val invites = req.startsWith("invites:")
            val folder = req.substringAfter(':', "").takeIf { it.isNotBlank() } ?: return@LaunchedEffect
            val mine = try { ctx.backend.projects().firstOrNull { it.id == folder } } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            if (mine != null) { if (!invites) selected = mine; return@LaunchedEffect }
            val pending = try { ctx.backend.repository?.sharedFolders()?.invitations()?.results?.any { it.folderId == folder } } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
            invitationGone = pending == false
        }
        val open = selected
        if (open == null) ProjectList(ctx, onSelect = { selected = it }, invitationGone = invitationGone) else ProjectDetail(ctx, open, onBack = { selected = null }, onChanged = { selected = it })
    }
}

@Composable
private fun ProjectList(ctx: PanelContext, onSelect: (HistoryProject) -> Unit, invitationGone: Boolean = false) {
    val c = BrainTheme.colors
    val load = rememberPanelLoad("projects") { ctx.backend.projects() }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.panel_nav_projects), ctx.close, subtitle = stringResource(Res.string.panel_projects_sub))
        if (invitationGone) Text(stringResource(Res.string.shared_invitation_gone), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        // SPEC §404: a person with a work space starts a work chat (or a new work project) from here
        io.github.enricof64.eri.chatui.spaces.NewWorkChatButton(ctx.controller, Modifier.padding(horizontal = 16.dp, vertical = 4.dp), ctx.controller.spaces?.devStart)
        var query by androidx.compose.runtime.remember { mutableStateOf("") }
        var pins by androidx.compose.runtime.remember { mutableStateOf(emptyMap<String, Boolean>()) }
        val scope = androidx.compose.runtime.rememberCoroutineScope()
        val repo = ctx.backend.repository
        load.Body { loaded ->
            val projects = loaded.map { p -> pins[p.id]?.let { p.copy(pinned = it) } ?: p }
            if (projects.isNotEmpty()) io.github.enricof64.eri.chat.ui.ProjectSearchField(query, { query = it }, Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
            val matching = io.github.enricof64.eri.chat.ui.filterProjects(projects, query)
            val pinned = matching.filter { it.pinned }
            val searching = query.isNotBlank()
            val onPin: ((HistoryProject, Boolean) -> Unit)? = repo?.let { r ->
                { p, on ->
                    pins = pins + (p.id to on)
                    scope.launch {
                        try { r.history().updateProject(p.id, ProjectPatch(pinned = on)) } catch (e: CancellationException) { throw e } catch (e: Exception) { pins = pins - p.id }
                    }
                }
            }
            val sharing = androidx.compose.runtime.remember(repo) { repo?.let { r -> ProjectSharing(scope, { r.sharedFolders() }, { r.history().info().sharedFolders }) } }
            sharing?.onChanged = { load.reload() }
            io.github.enricof64.eri.chat.ui.SharedInvitationsList(sharing)
            if (projects.isEmpty()) {
                Text(stringResource(Res.string.panel_projects_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
            } else LazyColumn(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                if (!searching || pinned.isNotEmpty()) {
                    item("pinned-header") { io.github.enricof64.eri.chat.ui.PinnedHeader(empty = pinned.isEmpty()) }
                    items(pinned, key = { "pin-" + it.id }) { p -> ProjectCard(p, onPin) { onSelect(p) } }
                }
                if (searching && matching.isEmpty()) item("no-match") {
                    Text(stringResource(Res.string.projects_no_match), style = BrainType.bodySmall, color = c.t3)
                }
                item("all-header") { Overline(stringResource(Res.string.projects_all), Modifier.padding(top = 8.dp)) }
                items(matching.filterNot { it.pinned }, key = { it.id }) { p -> ProjectCard(p, onPin) { onSelect(p) } }
            }
        }
    }
}

@Composable
private fun ProjectCard(p: HistoryProject, onPin: ((HistoryProject, Boolean) -> Unit)?, onClick: () -> Unit) {
    io.github.enricof64.eri.chat.ui.ProjectListRow(p, p.description.ifBlank { null }, onPin?.let { f -> { on: Boolean -> f(p, on) } }, onClick)
}

@Composable
private fun ProjectDetail(ctx: PanelContext, p: HistoryProject, onBack: () -> Unit, onChanged: (HistoryProject) -> Unit) {
    val agents = rememberPanelLoad("agents-of-${p.id}") { ctx.backend.agents() }
    // SPEC §404.2: the chats of a work project are read in ITS space
    val chats = rememberPanelLoad("chats-of-${p.id}") {
        ctx.controller.enterSpace(io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(p))
        try { ctx.backend.projectChats(p.id) } finally { ctx.controller.enterSpace(null) }
    }
    val c = BrainTheme.colors
    val scope = androidx.compose.runtime.rememberCoroutineScope()
    val workSpace = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(p)
    var asking by androidx.compose.runtime.remember(p.id) { mutableStateOf(false) }
    val agentList = (agents.state as? PanelLoad.Ok)?.value.orEmpty()
    val agentName = agentList.firstOrNull { it.id == p.defaultAgentId }?.name
    val newIn = listOfNotNull(p.name, agentName).joinToString(" · ")
    val repo = ctx.backend.repository
    // a managed (Work) project's name, colour and instructions are the project's own: read-only here
    val editable = repo != null && !p.system && !p.managed
    fun patch(body: ProjectPatch) {
        val r = repo ?: return
        scope.launch {
            try { onChanged(r.history().updateProject(p.id, body)) } catch (e: CancellationException) { throw e } catch (e: Exception) { /* the page keeps what it shows */ }
        }
    }
    val sharing = androidx.compose.runtime.remember(repo) { repo?.let { r -> ProjectSharing(scope, { r.sharedFolders() }, { r.history().info().sharedFolders }) } }
    val page = ProjectPageActions(
        onBack = onBack,
        onNewChat = { if (workSpace != null && ctx.controller.spaces != null) asking = true else ctx.controller.newChat(p.id, p.defaultAgentId, newIn) },
        onSaveInstructions = if (editable) { text -> patch(ProjectPatch(instructions = text)) } else null,
        onPickAgent = if (editable) { id -> patch(ProjectPatch(defaultAgentId = id.orEmpty())) } else null,
        memory = repo?.let { r -> androidx.compose.runtime.remember(r) { io.github.enricof64.eri.chat.ui.AutoProjectMemory(SectionsProjectMemory { r.sections() }, io.github.enricof64.eri.chat.ui.WorkProjectMemory { r.sharedFolders() }) } },
        hub = repo?.let { r -> io.github.enricof64.eri.chat.ui.WikiProjectHub(openBrain = ctx.controller::openBrainProject) { r.clientFor(r.profiles.state.value.active?.id.orEmpty(), ::WikiApi) } },
        tasks = repo?.let { r -> io.github.enricof64.eri.tasks.ui.ApiProjectTasksRemote { r.clientFor(r.profiles.state.value.active?.id.orEmpty(), { u, t, h -> io.github.enricof64.eri.tasks.data.TasksApi(u, t, h) }) } },
        chatCount = (chats.state as? PanelLoad.Ok)?.value?.size,
        onPin = if (repo != null && !p.system) { on -> patch(ProjectPatch(pinned = on)) } else null,
        sharing = sharing,
    )
    Column(Modifier.fillMaxSize().background(c.bg)) {
        ProjectPageLayout(p, agentList, stringResource(Res.string.chat_reply_assistant), page) {
            when (val s = chats.state) {
                PanelLoad.Loading -> item("loading") { Text("…", Modifier.padding(horizontal = 20.dp), color = c.t3) }
                is PanelLoad.Failed -> item("failed") { Text(stringResource(Res.string.chat_error_generic), Modifier.padding(horizontal = 20.dp), style = BrainType.bodySmall, color = c.rose) }
                is PanelLoad.Ok -> if (s.value.isEmpty()) item("empty") {
                    Text(stringResource(Res.string.panel_project_no_chats), Modifier.padding(horizontal = 20.dp), style = BrainType.bodySmall, color = c.t3)
                } else items(s.value, key = { it.id }) { cv ->
                    Column(Modifier.fillMaxWidth().clickable { ctx.controller.openInSpace(cv.id, workSpace) }.padding(horizontal = 20.dp, vertical = 10.dp)) {
                        Text(cv.title.ifBlank { stringResource(Res.string.chat_untitled) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        relativeAge(cv.updatedAt)?.let { Text(it, style = BrainType.meta, color = c.t3) }
                    }
                }
            }
        }
        if (asking && workSpace != null) io.github.enricof64.eri.chat.ui.WorkChatVisibilityDialog(
            projectName = p.name, spaceName = p.space?.name.orEmpty(),
            showSpace = p.space?.name != null && ctx.controller.spaces?.workSpaces?.value?.size.let { n -> n != null && n > 1 },
            blocked = ctx.controller.workChatBlocked(),
            onStart = { private -> asking = false; ctx.controller.newWorkChat(workSpace, p.id, p.defaultAgentId, private, newIn) },
            onDismiss = { asking = false },
        )
    }
}
