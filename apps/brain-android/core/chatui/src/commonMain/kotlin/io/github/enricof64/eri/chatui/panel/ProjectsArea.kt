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
        val open = selected
        if (open == null) ProjectList(ctx, onSelect = { selected = it }) else ProjectDetail(ctx, open, onBack = { selected = null })
    }
}

@Composable
private fun ProjectList(ctx: PanelContext, onSelect: (HistoryProject) -> Unit) {
    val c = BrainTheme.colors
    val load = rememberPanelLoad("projects") { ctx.backend.projects() }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.panel_nav_projects), ctx.close, subtitle = stringResource(Res.string.panel_projects_sub))
        // SPEC §404: a person with a work space starts a work chat (or a new work project) from here
        io.github.enricof64.eri.chatui.spaces.NewWorkChatButton(ctx.controller, Modifier.padding(horizontal = 16.dp, vertical = 4.dp), ctx.controller.spaces?.devStart)
        load.Body { projects ->
            if (projects.isEmpty()) {
                Text(stringResource(Res.string.panel_projects_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
            } else LazyColumn(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                items(projects, key = { it.id }) { p -> ProjectCard(p) { onSelect(p) } }
            }
        }
    }
}

@Composable
private fun ProjectCard(p: HistoryProject, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(20.dp)
    Row(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        PanelBadge(p.icon?.takeIf { it.isNotBlank() && it.length <= 4 } ?: p.name.trim().firstOrNull()?.uppercase().orEmpty(), p.color, 44)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(p.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                if (PanelRules.isWork(p)) PanelMarker(stringResource(Res.string.panel_work))
            }
            if (p.description.isNotBlank()) Text(p.description, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        p.conversationCount?.takeIf { it > 0 }?.let { n ->
            Text(stringResource(Res.string.panel_projects_chats_count, n), style = BrainType.meta, color = c.t2)
        }
    }
}

@Composable
private fun ProjectDetail(ctx: PanelContext, p: HistoryProject, onBack: () -> Unit) {
    val c = BrainTheme.colors
    val agents = rememberPanelLoad("agents-of-${p.id}") { if (p.defaultAgentId != null) ctx.backend.agents() else emptyList() }
    // SPEC §404.2: the chats of a work project are read in ITS space
    val chats = rememberPanelLoad("chats-of-${p.id}") {
        ctx.controller.enterSpace(io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(p))
        try { ctx.backend.projectChats(p.id) } finally { ctx.controller.enterSpace(null) }
    }
    val workSpace = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(p)
    var asking by androidx.compose.runtime.remember(p.id) { mutableStateOf(false) }
    val agentName = (agents.state as? PanelLoad.Ok)?.value?.firstOrNull { it.id == p.defaultAgentId }?.name
    val newIn = listOfNotNull(p.name, agentName).joinToString(" · ")
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(p.name, onBack, subtitle = p.description.ifBlank { null })
        LazyColumn(contentPadding = androidx.compose.foundation.layout.PaddingValues(bottom = Space.xl)) {
            item("head") {
                Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                        if (PanelRules.isWork(p)) PanelMarker(stringResource(Res.string.panel_work))
                        if (p.defaultAgentId != null) Text(
                            stringResource(Res.string.panel_project_default_agent) + ": " + (agentName ?: "…"),
                            style = BrainType.meta, color = c.t2,
                        )
                    }
                    BrainButton(
                        stringResource(Res.string.panel_project_new_chat),
                        onClick = { if (workSpace != null && ctx.controller.spaces != null) asking = true else ctx.controller.newChat(p.id, p.defaultAgentId, newIn) },
                        icon = Icons.Rounded.Add, height = 40.dp,
                    )
                }
            }
            if (p.knowledgeFolders.isNotEmpty()) {
                item("folders-head") { Overline(stringResource(Res.string.panel_project_folders), Modifier.padding(start = 20.dp, top = 16.dp, bottom = 6.dp)) }
                items(p.knowledgeFolders, key = { it.provider + it.path }) { f ->
                    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Icon(Icons.Rounded.FolderOpen, null, Modifier.padding(0.dp), tint = c.t3)
                        Column {
                            Text(f.name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            Text(f.path, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
            item("chats-head") { Overline(stringResource(Res.string.panel_project_chats), Modifier.padding(start = 20.dp, top = 16.dp, bottom = 6.dp)) }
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
