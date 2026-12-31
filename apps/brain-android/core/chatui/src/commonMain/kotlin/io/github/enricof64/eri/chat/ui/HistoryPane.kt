// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.chat.UniqueKeys
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.DriveFileMove
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Api
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.AutoAwesomeMosaic
import androidx.compose.material.icons.rounded.ChatBubbleOutline
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Extension
import androidx.compose.material.icons.rounded.FilterList
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Forum
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.MoveToInbox
import androidx.compose.material.icons.rounded.Person
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.RecordVoiceOver
import androidx.compose.material.icons.rounded.ManageAccounts
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.Construction
import androidx.compose.material.icons.rounded.SupportAgent
import androidx.compose.material.icons.rounded.Unarchive
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.chat.history.RowKind
import io.github.enricof64.eri.chat.history.Unread
import io.github.enricof64.eri.shared.history.AgentFilter
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.Snippet
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.Overline
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.rounded.ChatBubble
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.Handyman
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filter
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class HistoryPaneActions(
    val onNewChat: (projectId: String?) -> Unit,
    val onOpen: (HistoryConversation) -> Unit,
    /** null = every category. */
    val onCategory: (ChatCategory?) -> Unit,
    /** The «Agenti» segment: only the chats held with an agent (any agent). */
    val onAgentsTab: () -> Unit = {},
    /** A chip under the segments (Agenti active): narrow to that agent, again = every agent. */
    val onAgentChip: (String) -> Unit = {},
    val onScope: (ConversationScope) -> Unit,
    val onArchived: (Boolean) -> Unit,
    val onProject: (String?) -> Unit,
    val onQuery: (String) -> Unit,
    val onLoadMore: () -> Unit,
    val onRetry: () -> Unit,
    val onEditProject: (HistoryProject?) -> Unit,
    val onDeleteProject: (HistoryProject) -> Unit,
    val onRename: (HistoryConversation) -> Unit,
    val onPin: (HistoryConversation, Boolean) -> Unit,
    val onArchive: (HistoryConversation, Boolean) -> Unit,
    val onMove: (HistoryConversation) -> Unit,
    val onDelete: (HistoryConversation) -> Unit,
    /** Opens the agents screen (SPEC §17): pick one and chat; null = no entry. */
    val onAgents: (() -> Unit)? = null,
    /** Opens the Crew page (brain-assist SPEC §854); null = crews are off, no entry. */
    val onCrews: (() -> Unit)? = null,
    val onSafety: (() -> Unit)? = null,
    /** Opens the Agent Studio (SPEC §17.7); null = no entry. */
    val onOpenStudio: (() -> Unit)? = null,
    /** Pages of the panel: scheduled tasks, projects, artifacts, code. */
    /** null = no entry in the account menu (ERI Chat on iOS keeps the scheduled tasks in its own tiles). */
    val onOpenSchedules: (() -> Unit)? = {},
    /** «Cestino» (SPEC §74): the chats deleted in the last 30 days; null = no entry. */
    val onOpenTrash: (() -> Unit)? = {},
    val onOpenProjects: () -> Unit = {},
    /** Invitations to a shared folder / project waiting for an answer: a small count on the Projects tile (0 = none). */
    val pendingInvitations: Int = 0,
    val onOpenArtifacts: () -> Unit = {},
    /** null = Code is not offered to this profile (owner only, SPEC §25). */
    val onOpenCode: (() -> Unit)? = {},
    /** «Account / Profilo»: who is connected, change token, log out; null = no entry. */
    val onOpenAccount: (() -> Unit)? = null,
    /** «File del progetto» (SPEC §21.7) of a project with linked folders; null = no entry. */
    val onProjectFiles: ((HistoryProject) -> Unit)? = null,
)

@Composable
fun categoryLabel(c: ChatCategory): String = stringResource(
    when (c) {
        ChatCategory.CHAT -> Res.string.category_chat
        ChatCategory.ASSISTANT -> Res.string.category_assistant
        ChatCategory.WHATSAPP -> Res.string.category_whatsapp
        ChatCategory.SECRETARY -> Res.string.category_secretary
        ChatCategory.API -> Res.string.category_api
        ChatCategory.IMPORTED -> Res.string.category_imported
        ChatCategory.CODE -> Res.string.category_code
    },
)

/** The drawer's «Tutte / Chat / Voce / Code» filter (redesign v1) on top of the category filter. */
enum class RecentsFilter(val category: ChatCategory?) { ALL(null), CHAT(ChatCategory.CHAT), VOICE(ChatCategory.ASSISTANT), CODE(ChatCategory.CODE), AGENTS(null);
    companion object {
        /**
         * The segment lit: «Agenti» while any agent filter is on, else the one of [c]; null = another category picked
         * from the search filters (no segment lit).
         */
        fun of(c: ChatCategory?, agents: Set<String> = emptySet()): RecentsFilter? =
            if (agents.isNotEmpty()) AGENTS else entries.firstOrNull { it != AGENTS && it.category == c }
    }
}

/**
 * The drawer (redesign v1, 300 dp): orb + app name + search; a 3×2 grid of
 * tiles (Progetti, Code, Artefatti, Pianificate, Agenti, Studio); «RECENTI»
 * with the Tutte / Chat / Voce / Code segments; rows with an icon, the title, agent
 * · time and the unread dot (the open chat on s2); the avatar (account,
 * sources, archive) and the «Nuova chat» pill at the bottom. Searching shows
 * every filter (all categories, whose, archived).
 */
@Composable
fun HistoryPane(
    state: HistoryState,
    selectedId: String?,
    appName: String,
    showScope: Boolean,
    actions: HistoryPaneActions,
    modifier: Modifier = Modifier,
    /** Who is using the app: initials in the avatar, name in its menu. */
    userName: String = "",
    /** The agent's name of a conversation (`agent_id`), for the «agent · time» line; null = the assistant. */
    agentName: (String?) -> String? = { null },
    /** SPEC §432: the roster the agent filter offers; null = not loaded yet. [agentsFailed]: the last load failed. */
    agents: List<io.github.enricof64.eri.shared.history.ChatAgent>? = null,
    agentsFailed: Boolean = false,
    /** The orb's state (ERI working on the open chat). */
    orbMode: io.github.enricof64.eri.ui.components.OrbMode = io.github.enricof64.eri.ui.components.OrbMode.IDLE,
    /** Where the open chat answers: the orb shows «on the phone» off the server. */
    orbLink: ChatOrbLink = ChatOrbLink.SERVER,
    /** The space switcher (SPEC §56), under the header; null = one space only (nothing new is shown). */
    spaceBar: (@Composable () -> Unit)? = null,
    /** #30: whether space labels are shown in project chips (multi-space installs only). */
    showSpace: Boolean = false,
    /** The «Serve a te» card (SPEC §421), under the space bar; null = nothing waiting or not offered. */
    needsYou: (@Composable () -> Unit)? = null,
    /** The messages written without a connection and not sent yet (SPEC §767); null = none wait. */
    waiting: (@Composable () -> Unit)? = null,
    /** Replaces the six navigation tiles (ERI Chat on iOS draws its own panel tiles); null = Android's [NavTiles]. */
    tiles: (@Composable () -> Unit)? = null,
    /** Phone layout: Crew, Studio and Safety are not tiles (they are tabs inside Agents and a row in the profile). false = the full grid. */
    crewStudioSafetyInAgents: Boolean = false,
    /** First item of the list, above the rows (the offline banner and the messages waiting on iOS); null = nothing. */
    listHead: (@Composable () -> Unit)? = null,
    /** Whether a row's menu offers «Move to project»; Android: any chat the person can edit. */
    canMove: (HistoryConversation) -> Boolean = { !it.readOnly },
    /** The avatar of a person without a name shows a person glyph, not «?» (iOS knows no name). */
    anonymousAvatar: Boolean = false,
) {
    val agentById = remember(agents) { agents?.associateBy { it.id }.orEmpty() }
    val agentOf: (String?) -> io.github.enricof64.eri.shared.history.ChatAgent? = { id -> id?.let { agentById[it] } }
    val f = state.filter
    val c = BrainTheme.colors
    val list = rememberLazyListState()
    var searching by remember { mutableStateOf(f.searching) }
    LaunchedEffect(list) {
        snapshotFlow { list.layoutInfo.let { i -> (i.visibleItemsInfo.lastOrNull()?.index ?: 0) >= i.totalItemsCount - 4 } }
            .distinctUntilChanged()
            .filter { it }
            .collect { actions.onLoadMore() }
    }

    Column(modifier.fillMaxSize().background(c.bg)) {
        if (searching) {
            SearchBar(f.query, actions.onQuery) {
                searching = false
                actions.onQuery("")
            }
            Filters(state, showScope, actions)
            AgentChips(agents, f.agents, agentsFailed, actions.onAgentChip)
        } else {
            Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 10.dp, top = 12.dp, bottom = 10.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                io.github.enricof64.eri.ui.components.EriOrb(Modifier.orbLinkSemantics(orbLink), size = 28.dp, mode = orbMode, style = io.github.enricof64.eri.ui.components.OrbStyle.TopBar,
                    onDevice = orbLink.onDevice)
                Text(appName, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s18, letterSpacing = (-0.3).sp), color = c.t1, modifier = Modifier.weight(1f),
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                ChatIconButton(Icons.Rounded.Search, stringResource(Res.string.search_open), { searching = true }, size = 40.dp)
            }
            spaceBar?.let { bar -> Box(Modifier.padding(start = 20.dp, end = 20.dp, bottom = 10.dp)) { bar() } }
            needsYou?.let { card -> Box(Modifier.padding(start = 14.dp, end = 14.dp, bottom = 10.dp)) { card() } }
            waiting?.invoke()
            if (tiles != null) tiles() else NavTiles(actions, crewStudioSafetyInAgents)
        }

        if (!searching) {
            RecentsHeader(f.category, f.agents, f.archived, actions.onCategory, actions.onAgentsTab)
            AgentChips(agents, f.agents, agentsFailed, actions.onAgentChip)
        } else Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        LazyColumn(state = list, contentPadding = PaddingValues(start = 10.dp, end = 10.dp, top = 4.dp, bottom = Space.lg), modifier = Modifier.weight(1f)) {
            listHead?.let { head -> item("head") { head() } }
            if (state.offline) item("offline") {
                Text(stringResource(Res.string.offline_list), style = BrainType.meta, color = c.rose,
                    modifier = Modifier.padding(horizontal = 12.dp, vertical = Space.xs))
            }
            if (state.pinned.isNotEmpty() && !searching) {
                item("pinned-head") { SectionLabel(stringResource(Res.string.section_pinned)) }
                items(UniqueKeys.unique(state.pinned, "history.pinned") { it.id }, key = { "p-" + it.id }) { cv -> ConversationRow(cv, cv.id == selectedId, state, actions, agentName, agentOf, showSpace = showSpace, canMove = canMove) }
                item("recent-label") { SectionLabel(stringResource(if (f.archived) Res.string.section_archived else Res.string.section_recent)) }
            }
            if (searching) item("results-head") { SectionLabel(stringResource(Res.string.section_results)) }
            items(UniqueKeys.unique(state.items, "history.items") { it.id }, key = { it.id }) { cv -> ConversationRow(cv, cv.id == selectedId, state, actions, agentName, agentOf, showSpace = showSpace, canMove = canMove) }
            when {
                state.loading -> item("loading") { Loading() }
                state.error != null -> item("error") { ErrorBox(state.error.orEmpty(), actions.onRetry) }
                state.items.isEmpty() && state.pinned.isEmpty() -> item("empty") {
                    Text(stringResource(when {
                        f.searching -> Res.string.search_empty
                        f.agents.isNotEmpty() -> Res.string.agents_tab_empty
                        else -> Res.string.list_empty
                    }), style = BrainType.bodySmall,
                        color = c.t3, modifier = Modifier.padding(12.dp))
                }
                state.loadingMore -> item("more") { Loading() }
            }
            if (f.archived && !searching) item("archive-back") {
                Row(
                    Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.row)).clickable { actions.onArchived(false) }.padding(horizontal = 12.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Icon(Icons.Rounded.Unarchive, null, Modifier.size(19.dp), tint = c.t3)
                    Text(stringResource(Res.string.back_from_archive), style = BrainType.bodySmall, color = c.t1)
                }
            }
        }
        Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        BottomBar(userName, actions, anonymousAvatar)
    }
}

// ── header, search, filters ────────────────────────────────────────────────

@Composable
private fun SearchBar(query: String, onQuery: (String) -> Unit, onClose: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(start = Space.xs, end = 14.dp, top = 12.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        ChatIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.search_close), onClose, size = 40.dp)
        io.github.enricof64.eri.ui.components.BrainSearchField(query, onQuery, stringResource(Res.string.search_hint), Modifier.weight(1f))
        if (query.isNotEmpty()) ChatIconButton(Icons.Rounded.Close, stringResource(Res.string.clear_search), { onQuery("") }, size = 40.dp)
    }
}

/** Every filter, shown while searching: category, whose, archived. */
@Composable
private fun Filters(state: HistoryState, showScope: Boolean, actions: HistoryPaneActions) {
    val f = state.filter
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = Space.xs),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        val agentsOn = f.agents.isNotEmpty()
        BrainChip(stringResource(Res.string.filter_all), selected = f.category == null && !agentsOn, onClick = { actions.onCategory(null) })
        ChatCategory.entries.forEach { c ->
            val n = state.counts?.get(c)
            BrainChip(if (n != null) "${categoryLabel(c)} · $n" else categoryLabel(c), selected = c == f.category && !agentsOn,
                onClick = { actions.onCategory(if (c == f.category) null else c) })
        }
        BrainChip(stringResource(Res.string.recents_agents), selected = agentsOn, onClick = { if (agentsOn) actions.onCategory(null) else actions.onAgentsTab() })
    }
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = Space.xs),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (showScope) listOf(
            ConversationScope.ALL to Res.string.scope_all,
            ConversationScope.MINE to Res.string.scope_mine,
            ConversationScope.SHARED to Res.string.scope_shared,
        ).forEach { (s, label) ->
            BrainChip(stringResource(label), selected = s == f.scope, onClick = { actions.onScope(s) })
        }
        BrainChip(stringResource(Res.string.filter_archived), selected = f.archived, onClick = { actions.onArchived(!f.archived) }, icon = Icons.Rounded.Archive)
    }
}

/**
 * The Tutte / Chat / Voce / Code / Agenti segments, full width (5 fit a 300 dp drawer: equal weights, 11 sp). The
 * «ARCHIVIATE» label shows only in the archive; «Agenti» is the agent filter set to every agent (client-side).
 */
@Composable
private fun RecentsHeader(category: ChatCategory?, agents: Set<String>, archived: Boolean, onCategory: (ChatCategory?) -> Unit, onAgentsTab: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().drawTopLine(c.line).padding(start = 14.dp, end = 14.dp, top = 8.dp, bottom = 6.dp)) {
        if (archived) Text(stringResource(Res.string.section_archived).uppercase(), Modifier.padding(start = 6.dp, bottom = 4.dp), style = BrainType.overline, color = c.t3, maxLines = 1)
        val current = RecentsFilter.of(category, agents)
        Row(Modifier.fillMaxWidth().clip(CircleShape).background(c.s2).padding(3.dp)) {
            RecentsFilter.entries.forEach { r ->
                val on = r == current
                val label = stringResource(when (r) {
                    RecentsFilter.ALL -> Res.string.filter_all
                    RecentsFilter.CHAT -> Res.string.category_chat
                    RecentsFilter.VOICE -> Res.string.recents_voice
                    RecentsFilter.CODE -> Res.string.recents_code
                    RecentsFilter.AGENTS -> Res.string.recents_agents
                })
                Box(
                    Modifier.weight(1f).height(28.dp).clip(CircleShape).background(if (on) c.s1 else Color.Transparent)
                        .clickable(role = androidx.compose.ui.semantics.Role.Tab) { if (r == RecentsFilter.AGENTS) onAgentsTab() else onCategory(r.category) }
                        .semantics { this.selected = on },
                    contentAlignment = Alignment.Center,
                ) { Text(label, style = BrainType.label.copy(fontSize = BrainFontSize.s11), color = if (on) c.t1 else c.t2, maxLines = 1, overflow = TextOverflow.Clip) }
            }
        }
    }
}

/** While «Agenti» is lit: one chip per agent (tap = only that one, again = every agent). Hidden otherwise. */
@Composable
private fun AgentChips(agents: List<io.github.enricof64.eri.shared.history.ChatAgent>?, selected: Set<String>, rosterFailed: Boolean, onChip: (String) -> Unit) {
    if (!DrawerAgentsTab.active(selected)) return
    val chips = DrawerAgentsTab.chips(agents, selected)
    if (chips.isEmpty() && !rosterFailed) return
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 14.dp, vertical = Space.xs),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        if (rosterFailed) Text(stringResource(Res.string.agents_tab_roster_failed), style = BrainType.meta, color = BrainTheme.colors.rose)
        chips.forEach { a ->
            val label = (a.emoji?.takeIf { it.isNotBlank() }?.let { "$it " } ?: "") + a.name.ifBlank { a.id }
            BrainChip(label, selected = selected == setOf(a.id), onClick = { onChip(a.id) })
        }
    }
}

private fun Modifier.drawTopLine(color: Color): Modifier = drawBehind {
    drawLine(color, androidx.compose.ui.geometry.Offset(0f, 0f), androidx.compose.ui.geometry.Offset(size.width, 0f), 1.dp.toPx())
}

// ── primary entries ────────────────────────────────────────────────────────

/** The 3×2 grid of the drawer: 64 dp tiles, radius 16, icon t2 + label 11.5. */
@Composable
private fun NavTiles(actions: HistoryPaneActions, hubMerged: Boolean) {
    val extras = AgentsHubLayout.drawerExtras(!hubMerged, actions.onCrews != null, actions.onOpenStudio != null, actions.onSafety != null)
    val tiles = listOfNotNull(
        NavTileSpec(Icons.Rounded.Folder, Res.string.nav_projects, actions.onOpenProjects, actions.pendingInvitations),
        actions.onOpenCode?.let { NavTileSpec(Icons.Rounded.Code, Res.string.nav_code, it) },
        NavTileSpec(Icons.Rounded.Dashboard, Res.string.nav_artifacts, actions.onOpenArtifacts),
        actions.onOpenSchedules?.let { NavTileSpec(Icons.Rounded.Schedule, Res.string.nav_scheduled, it) },
        actions.onAgents?.let { NavTileSpec(Icons.Rounded.SmartToy, Res.string.nav_agents, it) },
        actions.onCrews?.takeIf { extras.crew }?.let { NavTileSpec(Icons.Rounded.Groups, Res.string.crews_entry, it) },
        actions.onSafety?.takeIf { extras.safety }?.let { NavTileSpec(Icons.Rounded.Lock, Res.string.safety_entry, it) },
        actions.onOpenStudio?.takeIf { extras.studio }?.let { NavTileSpec(Icons.Rounded.Handyman, Res.string.nav_studio, it) },
    )
    Column(Modifier.fillMaxWidth().padding(start = 14.dp, end = 14.dp, top = 8.dp, bottom = 14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        tiles.chunked(3).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                row.forEach { t -> NavTile(t.icon, stringResource(t.label), t.open, Modifier.weight(1f), t.badge) }
                repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

private class NavTileSpec(val icon: ImageVector, val label: org.jetbrains.compose.resources.StringResource, val open: () -> Unit, val badge: Int = 0)

@Composable
private fun NavTile(icon: ImageVector, label: String, onClick: () -> Unit, modifier: Modifier, badge: Int = 0) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.field)
    Box(
        modifier.height(64.dp).clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable(role = androidx.compose.ui.semantics.Role.Button, onClick = onClick),
    ) {
        Column(
            Modifier.fillMaxSize(),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterVertically),
        ) {
            Icon(icon, null, Modifier.size(21.dp), tint = c.t2)
            Text(label, style = BrainType.label.copy(fontSize = BrainFontSize.s11_5), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        // SPEC §832: invitations waiting for an answer
        if (badge > 0) Text(
            if (badge > 9) "9+" else badge.toString(), style = BrainType.label.copy(fontSize = BrainFontSize.s11, fontWeight = FontWeight.Bold), color = c.bg,
            modifier = Modifier.align(Alignment.TopEnd).padding(top = 6.dp, end = 8.dp).clip(CircleShape).background(c.rose).padding(horizontal = 5.dp, vertical = 1.dp),
        )
    }
}

// ── bottom bar ─────────────────────────────────────────────────────────────

@Composable
private fun BottomBar(userName: String, actions: HistoryPaneActions, anonymousAvatar: Boolean = false) {
    var menu by remember { mutableStateOf(false) }
    val accountLabel = stringResource(Res.string.account_menu)
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(start = 14.dp, end = 14.dp, top = 12.dp, bottom = 18.dp), verticalAlignment = Alignment.CenterVertically) {
        Box {
            Box(
                Modifier.size(38.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape)
                    .clickable { menu = true }.semantics { contentDescription = accountLabel },
                contentAlignment = Alignment.Center,
            ) {
                if (anonymousAvatar && userName.isBlank()) Icon(Icons.Rounded.Person, null, Modifier.size(20.dp), tint = c.t2)
                else Text(initials(userName), style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s14), color = c.t1)
            }
            DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                if (userName.isNotBlank()) {
                    Text(userName, style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(horizontal = Space.lg, vertical = Space.sm))
                    HorizontalDivider()
                }
                actions.onOpenAccount?.let { open ->
                    DropdownMenuItem(text = { Text(stringResource(Res.string.account_page)) }, leadingIcon = { Icon(Icons.Rounded.ManageAccounts, null) },
                        onClick = { menu = false; open() })
                }
                actions.onOpenSchedules?.let { open ->
                    DropdownMenuItem(text = { Text(stringResource(Res.string.sched_title)) }, leadingIcon = { Icon(Icons.Rounded.Schedule, null) },
                        onClick = { menu = false; open() })
                }
                DropdownMenuItem(text = { Text(stringResource(Res.string.show_archived)) }, leadingIcon = { Icon(Icons.Rounded.Archive, null) },
                    onClick = { menu = false; actions.onArchived(true) })
                actions.onOpenTrash?.let { open ->
                    DropdownMenuItem(text = { Text(stringResource(Res.string.trash_title)) }, leadingIcon = { Icon(Icons.Rounded.Delete, null) },
                        onClick = { menu = false; open() })
                }
            }
        }
        Spacer(Modifier.weight(1f))
        BrainButton(stringResource(Res.string.new_chat), onClick = { actions.onNewChat(null) }, icon = Icons.Rounded.Add, height = 44.dp)
    }
}

/** "Ada Lovelace" → "AL"; "alice" → "A". */
fun initials(name: String): String = name.trim().split(' ', '-', '_', '.')
    .filter { it.isNotEmpty() }.take(2).joinToString("") { it.first().uppercase() }.ifEmpty { "?" }

// ── rows ────────────────────────────────────────────────────────────────────

fun kindIcon(kind: RowKind): ImageVector = when (kind) {
    RowKind.CHAT -> Icons.Rounded.ChatBubble
    RowKind.PROJECT -> Icons.Rounded.Folder
    RowKind.CODE -> Icons.Rounded.Code
    RowKind.ASSISTANT -> Icons.Rounded.RecordVoiceOver
    RowKind.WHATSAPP -> Icons.Rounded.Forum
    RowKind.SECRETARY -> Icons.Rounded.SupportAgent
    RowKind.API -> Icons.Rounded.Api
    RowKind.IMPORTED -> Icons.Rounded.MoveToInbox
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun ConversationRow(
    c: HistoryConversation,
    selected: Boolean,
    state: HistoryState,
    actions: HistoryPaneActions,
    agentName: (String?) -> String? = { null },
    /** The agent of an agent chat (its emoji is its glyph); null = unknown (list not read yet): the robot. */
    agentOf: (String?) -> ChatAgent? = { null },
    showSpace: Boolean = false,
    canMove: (HistoryConversation) -> Boolean = { !it.readOnly },
) {
    var menu by remember { mutableStateOf(false) }
    val p = BrainTheme.colors
    val project = state.projects.firstOrNull { it.id == c.projectId }
    val kind = Unread.kind(c)
    Box {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(RoundedCornerShape(Radii.row)).background(if (selected) p.s2 else Color.Transparent)
                .combinedClickable(onClick = { actions.onOpen(c) }, onLongClick = { menu = true })
                .padding(horizontal = 12.dp, vertical = 7.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            // SPEC §443 + §78.4: the agent of an agent chat wins over the voice icon (a dictated message makes `voice` true);
            // the spoken marker then sits beside the title
            when (RowLead.lead(c, kind, project != null)) {
                RowLead.Lead.PROJECT_BADGE -> ProjectBadge(project!!, 22)
                RowLead.Lead.AGENT -> {
                    val agent = agentOf(c.agentId)
                    if (agent != null) AgentGlyph(agent, size = 24.dp, ring = if (selected) p.s2 else p.bg)
                    else Icon(Icons.Rounded.SmartToy, stringResource(Res.string.row_agent_chat), Modifier.size(19.dp), tint = p.t3)
                }
                RowLead.Lead.VOICE -> Icon(kindIcon(RowKind.ASSISTANT), stringResource(Res.string.recents_voice), Modifier.size(19.dp), tint = p.t3)
                RowLead.Lead.KIND -> Icon(kindIcon(kind), categoryLabel(c.effectiveCategory), Modifier.size(19.dp), tint = p.t3)
            }
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (c.pinned) Icon(Icons.Rounded.PushPin, null, Modifier.size(12.dp).padding(end = 2.dp), tint = p.t2)
                    if (c.shared) Icon(Icons.Rounded.Groups, stringResource(Res.string.shared), Modifier.size(14.dp).padding(end = 2.dp), tint = p.t2)
                    if (c.readOnly) Icon(Icons.Rounded.Lock, stringResource(Res.string.read_only), Modifier.size(12.dp).padding(end = 2.dp), tint = p.t3)
                    // a row whose left icon is not the voice one (project badge, agent): the voice marker goes next to the title
                    if (RowLead.voiceMarker(c, kind, project != null)) Icon(Icons.Rounded.RecordVoiceOver, stringResource(Res.string.recents_voice),
                        Modifier.size(13.dp).padding(end = 2.dp), tint = p.t2)
                    Text(c.title.ifBlank { plainPreview(c.preview).ifBlank { stringResource(Res.string.untitled) } },
                        style = BrainType.bodySmall.copy(fontWeight = FontWeight.Medium, lineHeight = 17.sp), color = p.t1,
                        maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                }
                val snippet = c.match?.snippet
                if (snippet != null) {
                    val parts = remember(snippet) { Snippet.parse(snippet) }
                    Text(buildAnnotatedString {
                        parts.forEach { pt -> if (pt.highlighted) withStyle(SpanStyle(color = p.t1, fontWeight = FontWeight.SemiBold)) { append(pt.text) } else append(pt.text) }
                    }, style = BrainType.meta, color = p.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
                } else {
                    val who = when {
                        // SPEC §54.2: a work chat's project label («Recenti»), or the hint to file it
                        c.project != null && kind != RowKind.CODE -> c.project?.name
                        c.needsProject -> stringResource(Res.string.space_needs_project)
                        else -> null
                    } ?: when (kind) {
                        RowKind.CHAT, RowKind.PROJECT -> agentName(c.agentId) ?: project?.name
                        // «ERI Code · acme-care»
                        RowKind.CODE -> listOfNotNull(categoryLabel(ChatCategory.CODE), c.code?.project).joinToString(" · ")
                        else -> null
                    } ?: categoryLabel(c.effectiveCategory)
                    val sub = listOfNotNull(who, relativeTime(c.updatedAt)).joinToString(" · ")
                    if (c.project != null && kind != RowKind.CODE) {
                        // the project label as a small chip, the time beside it
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            // SPEC §78: «Recenti» mixes spaces: a work chat's chip says its space too, in the Lavoro tint
                            Text(listOfNotNull(c.space?.name?.ifBlank { null }?.takeIf { showSpace }, c.project!!.name).joinToString(" · "),
                                style = BrainType.meta.copy(fontSize = BrainFontSize.s11, lineHeight = 14.sp), color = if (c.spaceId != null) p.t1 else p.t2, maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                                modifier = Modifier.weight(1f, fill = false).clip(RoundedCornerShape(Radii.tag))
                                    .background(if (c.spaceId != null) p.lilac.copy(alpha = 0.16f) else p.s2).padding(horizontal = 6.dp, vertical = 1.dp))
                            if (c.visibility == "private") Icon(Icons.Rounded.Lock, stringResource(Res.string.space_chat_private_short), Modifier.size(11.dp), tint = p.t3)
                            relativeTime(c.updatedAt)?.let { Text(it, style = BrainType.meta.copy(fontSize = BrainFontSize.s11_5, lineHeight = 13.sp), color = p.t3, maxLines = 1) }
                        }
                    } else Text(sub, style = BrainType.meta.copy(fontSize = BrainFontSize.s11_5, lineHeight = 13.sp),
                        color = if (c.needsProject) p.rose else p.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            when {
                c.running -> RunningDot()
                state.unread(c, if (selected) c.id else null) -> StatusDot(p.t1, stringResource(Res.string.row_unread))
            }
        }
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            DropdownMenuItem(text = { Text(stringResource(Res.string.rename)) }, leadingIcon = { Icon(Icons.Rounded.Edit, null) },
                onClick = { menu = false; actions.onRename(c) })
            DropdownMenuItem(text = { Text(stringResource(if (c.pinned) Res.string.unpin else Res.string.pin)) }, leadingIcon = { Icon(Icons.Rounded.PushPin, null) },
                onClick = { menu = false; actions.onPin(c, !c.pinned) })
            DropdownMenuItem(text = { Text(stringResource(if (c.archived) Res.string.unarchive else Res.string.archive)) },
                leadingIcon = { Icon(if (c.archived) Icons.Rounded.Unarchive else Icons.Rounded.Archive, null) },
                onClick = { menu = false; actions.onArchive(c, !c.archived) })
            if (canMove(c)) DropdownMenuItem(text = { Text(stringResource(Res.string.move_to_project)) },
                leadingIcon = { Icon(Icons.AutoMirrored.Rounded.DriveFileMove, null) }, onClick = { menu = false; actions.onMove(c) })
            DropdownMenuItem(text = { Text(stringResource(Res.string.delete), color = MaterialTheme.colorScheme.error) },
                leadingIcon = { Icon(Icons.Rounded.Delete, null, tint = MaterialTheme.colorScheme.error) },
                onClick = { menu = false; actions.onDelete(c) })
        }
    }
}

@Composable
private fun StatusDot(color: Color, label: String) {
    Box(Modifier.size(7.dp).clip(CircleShape).background(color).semantics { contentDescription = label })
}

/** A turn is running: a pulsing dot. */
@Composable
private fun RunningDot() {
    val t = rememberInfiniteTransition(label = "running")
    val a by t.animateFloat(0.3f, 1f, infiniteRepeatable(tween(700), RepeatMode.Reverse), label = "pulse")
    Box(Modifier.alpha(a)) { StatusDot(BrainTheme.colors.amber, stringResource(Res.string.row_running)) }
}

/**
 * A project's glyph: the project's emoji (a folder when it has none) on a tile tinted with its colour, which also
 * rims the tile; without a colour, the neutral s2 tile. What the edit sheet previews is what the lists show.
 */
@Composable
fun ProjectBadge(p: HistoryProject, size: Int = 28) {
    val c = BrainTheme.colors
    val tint = parseColor(p.color)
    val shape = RoundedCornerShape((size * 0.32f).dp)
    val emoji = p.icon?.takeIf { it.isNotBlank() }
    Box(Modifier.size(size.dp).clip(shape).background(tint?.copy(alpha = 0.28f) ?: c.s2)
        .then(if (tint != null) Modifier.border(1.dp, tint.copy(alpha = 0.9f), shape) else Modifier), contentAlignment = Alignment.Center) {
        if (emoji != null) Text(emoji, fontSize = (size * 0.5f).sp)
        else Icon(Icons.Rounded.Folder, null, Modifier.size((size * 0.5f).dp), tint = c.t1)
    }
}

@Composable
fun SectionLabel(text: String) {
    Overline(text, Modifier.padding(start = 12.dp, top = 12.dp, bottom = 6.dp))
}

/** "5 min ago", "yesterday"… in the device language. */
fun relativeTime(epochSeconds: Double): String? = io.github.enricof64.eri.chatui.relativeAge(epochSeconds)

/** Preview line without Markdown marks (`**`, `#`, list bullets, backticks). */
fun plainPreview(md: String): String = md
    .replace(Regex("[*_`#>]+"), "")
    .replace(Regex("^\\s*[-+]\\s+"), "")
    .replace(Regex("\\s+"), " ")
    .trim()
