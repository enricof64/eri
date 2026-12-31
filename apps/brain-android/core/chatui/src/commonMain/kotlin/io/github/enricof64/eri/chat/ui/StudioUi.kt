// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agents_new
import io.github.enricof64.eri.chatui.resources.catalog_from_web
import io.github.enricof64.eri.chatui.resources.catalog_hub_error
import io.github.enricof64.eri.chatui.resources.catalog_web_action
import io.github.enricof64.eri.chatui.resources.catalog_web_update
import io.github.enricof64.eri.chatui.resources.more_actions
import io.github.enricof64.eri.chatui.resources.studio_chat
import io.github.enricof64.eri.chatui.resources.studio_delete
import io.github.enricof64.eri.chatui.resources.studio_duplicate
import io.github.enricof64.eri.chatui.resources.studio_edit
import io.github.enricof64.eri.chatui.resources.studio_export
import io.github.enricof64.eri.chatui.resources.studio_hide
import io.github.enricof64.eri.chatui.resources.studio_import
import io.github.enricof64.eri.chatui.resources.studio_install
import io.github.enricof64.eri.chatui.resources.studio_lead
import io.github.enricof64.eri.chatui.resources.studio_mine
import io.github.enricof64.eri.chatui.resources.studio_mine_empty
import io.github.enricof64.eri.chatui.resources.studio_needs_sources
import io.github.enricof64.eri.chatui.resources.studio_open
import io.github.enricof64.eri.chatui.resources.studio_others
import io.github.enricof64.eri.chatui.resources.studio_seg_agents
import io.github.enricof64.eri.chatui.resources.studio_seg_presets
import io.github.enricof64.eri.chatui.resources.studio_seg_sources
import io.github.enricof64.eri.chatui.resources.studio_shared
import io.github.enricof64.eri.chatui.resources.studio_show
import io.github.enricof64.eri.chatui.resources.studio_sub
import io.github.enricof64.eri.chatui.resources.studio_tab_skills
import io.github.enricof64.eri.chatui.resources.studio_templates_hint
import io.github.enricof64.eri.chatui.resources.studio_templates_hint_short
import io.github.enricof64.eri.chatui.resources.studio_title
import io.github.enricof64.eri.chatui.resources.studio_tools_all_short
import io.github.enricof64.eri.chatui.resources.studio_use_template
import io.github.enricof64.eri.chatui.resources.studio_tools_n

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.height
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.FileUpload
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import org.jetbrains.compose.resources.pluralStringResource
import androidx.compose.ui.platform.LocalUriHandler
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.chat.agents.AgentsState
import io.github.enricof64.eri.chat.studio.Studio
import io.github.enricof64.eri.chat.studio.StudioState
import io.github.enricof64.eri.chat.studio.StudioTab
import io.github.enricof64.eri.chat.studio.Catalog
import io.github.enricof64.eri.chat.studio.CatalogAction
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.history.AgentPresetCard
import io.github.enricof64.eri.shared.history.AgentTemplate
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.chat.agents.AgentLook
import androidx.compose.foundation.border
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.sp
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.IosShare
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.School
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Extension
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem

// The Agent Studio (SPEC §17.7, §19.8): a separate place to BUILD agents and
// their tool sources, next to the gallery where people pick who to talk to.
// The builder itself is AgentEditor (AgentsUi.kt); the pure logic studio/Studio.kt.

class StudioActions(
    val onClose: () -> Unit,
    val onTab: (StudioTab) -> Unit,
    /** A new chat with this agent. */
    val onChat: (ChatAgent) -> Unit,
    /** The builder: an agent, or a new one (null) pre-filled with a form (null = empty). */
    val onEdit: (ChatAgent?, AgentForm?) -> Unit,
    /** The builder of an agent known by id (an installed preset). */
    val onOpen: (String) -> Unit,
    val onDuplicate: (ChatAgent) -> Unit,
    val onExport: (ChatAgent) -> Unit,
    val onImport: () -> Unit,
    /** A packaged preset: installed, then opened in the builder. */
    val onInstall: (String) -> Unit,
    /** «Crea agente» on a tool source. */
    val onMakeAgent: (McpServer) -> Unit,
    val onLoad: () -> Unit,
    val onNotice: (String) -> Unit,
    val onHide: (ChatAgent, Boolean) -> Unit = { _, _ -> },
    val onDelete: (ChatAgent) -> Unit = { _ -> },
)

/**
 * The Studio (redesign v1): the page title, the segmented control Agenti /
 * Modelli / Sorgenti / Skill, then the tab. Agenti = the user's agents as
 * cards (Chatta / Modifica / ⋯); Modelli = templates and ready agents;
 * Sorgenti = the connected MCP/OpenAPI sources; Skill = ERI's skills (SPEC §42).
 */
@Composable
fun StudioPage(
    tab: StudioTab,
    agents: AgentsState,
    studio: StudioState,
    /** The «Tools» tab (the MCP sources screen): Android passes it, iOS leaves it out (web only). */
    sources: (@Composable () -> Unit)?,
    /** The «Skills» tab; null = not offered. */
    skills: (@Composable () -> Unit)?,
    actions: StudioActions,
    modifier: Modifier = Modifier,
) {
    LaunchedEffect(Unit) { actions.onLoad() }
    val tabs = listOfNotNull(StudioTab.AGENTS, StudioTab.PRESETS, StudioTab.SOURCES.takeIf { sources != null }, StudioTab.SKILLS.takeIf { skills != null })
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.studio_title), actions.onClose, subtitle = stringResource(Res.string.studio_sub)) {
            ChatIconButton(Icons.Rounded.FileUpload, stringResource(Res.string.studio_import), actions.onImport)
            ChatIconButton(Icons.Rounded.Add, stringResource(Res.string.agents_new), { actions.onEdit(null, null) })
        }
        io.github.enricof64.eri.ui.components.BrainSegmented(
            options = tabs.map { t ->
                stringResource(when (t) {
                    StudioTab.AGENTS -> Res.string.studio_seg_agents
                    StudioTab.PRESETS -> Res.string.studio_seg_presets
                    StudioTab.SOURCES -> Res.string.studio_seg_sources
                    StudioTab.SKILLS -> Res.string.studio_tab_skills
                })
            },
            selected = tabs.indexOf(tab).coerceAtLeast(0),
            onSelect = { i -> actions.onTab(tabs[i]) },
            modifier = Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
        )
        when (tab) {
            StudioTab.AGENTS -> StudioAgents(agents, actions)
            StudioTab.PRESETS -> StudioPresets(studio, actions, agents.agents)
            StudioTab.SOURCES -> sources?.invoke()
            StudioTab.SKILLS -> skills?.invoke()
        }
    }
}

@Composable
private fun StudioAgents(st: AgentsState, actions: StudioActions) {
    val lists = remember(st.agents) { Studio.lists(st.agents) }
    val c = BrainTheme.colors
    LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item("lead") {
            Text(stringResource(Res.string.studio_lead), style = BrainType.meta, color = c.t2, modifier = Modifier.padding(horizontal = 4.dp))
        }
        if (st.loading && st.agents.isEmpty()) item("load") { Loading() }
        st.error?.takeIf { st.agents.isEmpty() }?.let { e -> item("err") { Text(e, color = c.rose, style = BrainType.meta, modifier = Modifier.padding(4.dp)) } }
        agentSection("mine", Res.string.studio_mine, lists.mine, actions, empty = Res.string.studio_mine_empty)
        agentSection("shared", Res.string.studio_shared, lists.shared, actions)
        agentSection("others", Res.string.studio_others, lists.others, actions)
    }
}

private fun LazyListScope.agentSection(key: String, title: StringResource, list: List<ChatAgent>, actions: StudioActions, empty: StringResource? = null) {
    if (list.isEmpty() && empty == null) return
    item("h-$key") { Overline(stringResource(title), Modifier.padding(start = 4.dp, top = 6.dp)) }
    if (list.isEmpty() && empty != null) item("e-$key") {
        Text(stringResource(empty), style = BrainType.bodySmall, color = BrainTheme.colors.t2, modifier = Modifier.padding(horizontal = 4.dp))
    }
    items(list, key = { "$key-" + it.id }) { a -> StudioAgentCard(a, actions) }
}

/** An agent of the Studio: glyph, name, Mono meta (visibility · tools), description; Chatta / Modifica / ⋯. */
@Composable
private fun StudioAgentCard(a: ChatAgent, actions: StudioActions) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    io.github.enricof64.eri.ui.components.BrainCard(padding = PaddingValues(16.dp)) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            AgentTile(a, 40.dp)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(a.name, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s15), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                val tools = when {
                    a.tools == null -> stringResource(Res.string.studio_tools_all_short)
                    else -> a.tools!!.size.let { n -> pluralStringResource(Res.plurals.studio_tools_n, n, n) }
                }
                Text(listOf(agentScope(a), tools).joinToString(" · "), style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t2,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (a.description.isNotBlank()) Text(a.description, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        Spacer(Modifier.height(12.dp))
        Row(Modifier.padding(start = 52.dp), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.studio_chat), onClick = { actions.onChat(a) }, height = 32.dp)
            if (a.editable) io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.studio_edit), onClick = { actions.onEdit(a, null) },
                filled = false, height = 32.dp)
            Box {
                ChatIconButton(Icons.Rounded.MoreHoriz, stringResource(Res.string.more_actions), { menu = true }, size = 32.dp, iconSize = 17.dp, outline = true)
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text(stringResource(Res.string.studio_duplicate)) }, leadingIcon = { Icon(Icons.Rounded.ContentCopy, null) },
                        onClick = { menu = false; actions.onDuplicate(a) })
                    DropdownMenuItem(text = { Text(stringResource(Res.string.studio_export)) }, leadingIcon = { Icon(Icons.Rounded.IosShare, null) },
                        onClick = { menu = false; actions.onExport(a) })
                    DropdownMenuItem(text = { Text(stringResource(if (a.hidden) Res.string.studio_show else Res.string.studio_hide)) },
                        onClick = { menu = false; actions.onHide(a, !a.hidden) })
                    DropdownMenuItem(text = { Text(stringResource(Res.string.studio_delete)) }, leadingIcon = { Icon(Icons.Rounded.Delete, null) },
                        onClick = { menu = false; actions.onDelete(a) })
                }
            }
        }
    }
}

@Composable
private fun StudioPresets(st: StudioState, actions: StudioActions, agents: List<ChatAgent>) {
    val t = st.templates
    val c = BrainTheme.colors
    val rows = remember(t, st.catalog, agents) { Catalog.rows(t, st.catalog, agents) }
    LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item("lead") {
            Column(Modifier.padding(start = 4.dp, end = 4.dp, top = 4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Overline(stringResource(Res.string.studio_templates_hint_short))
                Text(stringResource(Res.string.studio_templates_hint), style = BrainType.meta, color = c.t3)
            }
        }
        if (t == null) item("load") { Loading() }
        if (rows.isNotEmpty()) item("catalog") {
            ListCard(rows) { row, _ ->
                if (row.template != null) {
                    Icon(templateIcon(row.template.id + " " + row.template.name), null, Modifier.size(21.dp), tint = c.t2)
                } else {
                    val dot = AgentLook.dot(AgentLook.kind(ChatAgent(row.key, name = row.name, emoji = row.emoji)))
                    Box(Modifier.size(8.dp).clip(CircleShape).background(dot?.let { c.dot(it) } ?: c.t3))
                }
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(row.name, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s14_5, fontWeight = FontWeight.Medium), color = c.t1, modifier = Modifier.weight(1f, fill = false))
                        if (row.origin != null) Text("Hub · ${row.origin}", style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t2)
                    }
                    if (row.description.isNotBlank()) Text(row.description, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (row.missingServers.isNotEmpty()) Text(stringResource(Res.string.studio_needs_sources, row.missingServers.joinToString(", ")), style = BrainType.meta, color = c.rose)
                    if (row.action == CatalogAction.INSTALL_ON_WEB || row.action == CatalogAction.UPDATE_ON_WEB)
                        Text(stringResource(Res.string.catalog_from_web), style = BrainType.meta, color = c.t3)
                }
                val buttonText = when (row.action) {
                    CatalogAction.USE_TEMPLATE -> Res.string.studio_use_template
                    CatalogAction.INSTALL -> Res.string.studio_install
                    CatalogAction.OPEN -> Res.string.studio_open
                    CatalogAction.INSTALL_ON_WEB -> Res.string.catalog_web_action
                    CatalogAction.UPDATE_ON_WEB -> Res.string.catalog_web_update
                }
                val uri = LocalUriHandler.current
                val webLink = io.github.enricof64.eri.shared.model.IntegrationsUi.link(st.integrations?.webBase, Catalog.webPath(row))
                io.github.enricof64.eri.ui.components.BrainButton(
                    stringResource(buttonText),
                    onClick = {
                        when (row.action) {
                            CatalogAction.USE_TEMPLATE -> actions.onEdit(null, Studio.formOf(row.template!!))
                            CatalogAction.INSTALL -> actions.onInstall(row.presetId!!)
                            CatalogAction.OPEN -> actions.onOpen(row.installedId!!)
                            CatalogAction.INSTALL_ON_WEB, CatalogAction.UPDATE_ON_WEB -> {
                                webLink?.takeIf { it.startsWith("https://") }?.let { runCatching { uri.openUri(it) } }
                            }
                        }
                    },
                    enabled = when (row.action) {
                        CatalogAction.INSTALL -> !st.busy
                        CatalogAction.INSTALL_ON_WEB, CatalogAction.UPDATE_ON_WEB -> webLink != null
                        else -> true
                    },
                    filled = row.action == CatalogAction.USE_TEMPLATE || row.action == CatalogAction.OPEN,
                    height = 30.dp
                )
            }
        }
        Catalog.hubErrors(st.catalog).forEach { hubName ->
            item("hub-err-$hubName") {
                Text(stringResource(Res.string.catalog_hub_error, hubName), style = BrainType.meta, color = c.rose, modifier = Modifier.padding(horizontal = 4.dp))
            }
        }
        item("imp") {
            io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.studio_import), onClick = actions.onImport, filled = false,
                icon = Icons.Rounded.FileUpload, modifier = Modifier.padding(top = 10.dp))
        }
    }
}

/** A card of rows separated by 1 px `line` (radius 22, padding 4×16): «Parti da un modello», «Agenti pronti». */
@Composable
private fun <T> ListCard(items: List<T>, row: @Composable androidx.compose.foundation.layout.RowScope.(T, Int) -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 4.dp)) {
        items.forEachIndexed { i, it ->
            Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp)) { row(it, i) }
            if (i < items.lastIndex) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        }
    }
}

/** A Material icon for an agent template (no emojis in the UI). */
private fun templateIcon(key: String): androidx.compose.ui.graphics.vector.ImageVector {
    val k = key.lowercase()
    return when {
        "research" in k || "ricerc" in k -> Icons.Rounded.Search
        "writ" in k || "scritt" in k -> Icons.Rounded.EditNote
        "tutor" in k -> Icons.Rounded.School
        "organi" in k -> Icons.Rounded.Inventory2
        "doc" in k -> Icons.Rounded.Description
        "tool" in k || "strument" in k || "server" in k -> Icons.Rounded.Extension
        else -> Icons.Rounded.AutoAwesome
    }
}
