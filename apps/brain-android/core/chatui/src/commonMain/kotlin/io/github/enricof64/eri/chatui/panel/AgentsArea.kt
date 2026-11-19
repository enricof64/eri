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
import androidx.compose.material.icons.rounded.History
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.rememberCoroutineScope
import io.github.enricof64.eri.chatui.ChatController
import io.github.enricof64.eri.chatui.proposals.ProposalsList
import io.github.enricof64.eri.chatui.proposals.ProposalsModel
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.proposals_entry
import io.github.enricof64.eri.chatui.resources.proposals_entry_count
import io.github.enricof64.eri.chatui.resources.proposals_entry_none
import io.github.enricof64.eri.chatui.resources.proposals_sub
import io.github.enricof64.eri.chatui.resources.proposals_title
import kotlinx.coroutines.CancellationException
import io.github.enricof64.eri.chatui.resources.panel_agent_continue
import io.github.enricof64.eri.chatui.resources.panel_agent_new_chat
import io.github.enricof64.eri.chatui.resources.panel_agent_starters
import io.github.enricof64.eri.chatui.resources.panel_agents_empty
import io.github.enricof64.eri.chatui.resources.panel_agents_group_mine
import io.github.enricof64.eri.chatui.resources.panel_agents_group_published
import io.github.enricof64.eri.chatui.resources.panel_agents_group_shared
import io.github.enricof64.eri.chatui.resources.panel_agents_sub
import io.github.enricof64.eri.chatui.resources.panel_nav_agents
import io.github.enricof64.eri.chatui.resources.panel_roster_title
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.RosterState
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Agents»: the gallery of the agents the person can use (own, of a shared account, published by others; archived and
 * hidden ones left out) and a sheet to start a chat with one or continue the last one.
 */
class AgentsArea : PanelArea {
    override val id: String get() = PanelRegistry.AGENTS
    override val icon: ImageVector get() = AgentsIcon

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_agents)

    @OptIn(ExperimentalMaterial3Api::class)
    @Composable
    override fun Page(ctx: PanelContext) {
        val c = BrainTheme.colors
        val load = rememberPanelLoad("agents") { PanelRules.galleryAgents(ctx.backend.agents()) }
        var picked by remember { mutableStateOf<ChatAgent?>(null) }
        // SPEC §425: the live roster, only when the server has it on (null/empty = this page is exactly as before)
        val roster = rememberPanelLoad("roster") { ctx.backend.rosterOrEmpty() }
        val live = RosterState.sorted((roster.state as? PanelLoad.Ok)?.value.orEmpty())
        // SPEC §423: the proposals inbox, only when the catalogue says so (null = hidden, the page is exactly as before)
        val inbox = rememberPanelLoad("proposals-summary") { try { ctx.backend.proposalsSummary() } catch (e: CancellationException) { throw e } catch (e: Exception) { null } }
        val inboxCount = (inbox.state as? PanelLoad.Ok)?.value?.pending
        // null = the list; "" = every agent's proposals; an id = that agent's
        var proposalsOf by remember { mutableStateOf<String?>(null) }
        val request = ctx.controller.panelRequest.collectAsState().value
        LaunchedEffect(request) {
            if (request == ChatController.PANEL_PROPOSALS) { proposalsOf = ""; ctx.controller.consumePanelRequest() }
        }
        proposalsOf?.let { who ->
            ProposalsPage(ctx, agentId = who.ifBlank { null }, onBack = { proposalsOf = null; inbox.reload() })
            return
        }
        Column(Modifier.fillMaxSize().background(c.bg)) {
            PanelPageHeader(stringResource(Res.string.panel_nav_agents), ctx.close, subtitle = stringResource(Res.string.panel_agents_sub))
            load.Body { agents ->
                if (agents.isEmpty()) Text(stringResource(Res.string.panel_agents_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
                else LazyColumn(
                    contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    if (inboxCount != null) item("proposals") { ProposalsEntry(inboxCount) { proposalsOf = "" } }
                    if (live.isNotEmpty()) {
                        item("live-h") { Overline(stringResource(Res.string.panel_roster_title), Modifier.padding(top = 10.dp, bottom = 2.dp)) }
                        items(live, key = { "live-" + it.id }) { e -> RosterRow(e, ctx, onProposals = if (inboxCount != null && e.pending.proposals > 0) ({ proposalsOf = e.id }) else null) }
                    }
                    agents.groupBy { PanelRules.group(it) }.entries.sortedBy { it.key }.forEach { (g, list) ->
                        item("h$g") {
                            Overline(stringResource(when (g) {
                                0 -> Res.string.panel_agents_group_mine
                                1 -> Res.string.panel_agents_group_shared
                                else -> Res.string.panel_agents_group_published
                            }), Modifier.padding(top = 10.dp, bottom = 2.dp))
                        }
                        items(list, key = { it.id }) { a -> AgentRow(a) { picked = a } }
                    }
                }
            }
        }
        picked?.let { a ->
            ModalBottomSheet(onDismissRequest = { picked = null }, containerColor = c.bg) { AgentSheet(a, ctx) { picked = null } }
        }
    }
}

/** «Proposals · N waiting for you»: the way into the inbox, drawn only when the server has it on. */
@Composable
private fun ProposalsEntry(pending: Int, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, if (pending > 0) c.rose else c.line), shape).clickable(onClick = onClick).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(stringResource(Res.string.proposals_entry), style = BrainType.cardTitle, color = c.t1)
        Text(if (pending > 0) stringResource(Res.string.proposals_entry_count, pending) else stringResource(Res.string.proposals_entry_none),
            style = BrainType.meta, color = if (pending > 0) c.rose else c.t3)
    }
}

/** The inbox as a page of the Agents area: header, then [ProposalsList]; Approve is after the device unlock when the host has one. */
@Composable
private fun ProposalsPage(ctx: PanelContext, agentId: String?, onBack: () -> Unit) {
    val c = BrainTheme.colors
    val source = ctx.backend.proposals
    val scope = rememberCoroutineScope()
    val model = remember(source) { source?.let { ProposalsModel(it, scope, ctx.controller.deviceGate) } }
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(stringResource(Res.string.proposals_title), onBack, subtitle = stringResource(Res.string.proposals_sub))
        if (model != null) ProposalsList(model, agentId, onShowAll = null)
    }
}

@Composable
private fun AgentRow(a: ChatAgent, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(18.dp)
    Row(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape).clickable(onClick = onClick).padding(14.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        PanelBadge(PanelRules.glyph(a), a.color, 44)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(a.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (a.description.isNotBlank()) Text(a.description, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun AgentSheet(a: ChatAgent, ctx: PanelContext, dismiss: () -> Unit) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp).padding(bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            PanelBadge(PanelRules.glyph(a), a.color, 52)
            Text(a.name, style = BrainType.screenTitle, color = c.t1, modifier = Modifier.weight(1f))
        }
        if (a.description.isNotBlank()) Text(a.description, style = BrainType.body, color = c.t2)
        if (a.starters.isNotEmpty()) {
            Overline(stringResource(Res.string.panel_agent_starters))
            a.starters.forEach { Text("• $it", style = BrainType.bodySmall, color = c.t2) }
        }
        BrainButton(stringResource(Res.string.panel_agent_new_chat), onClick = { dismiss(); ctx.controller.newChat(null, a.id, a.name) }, icon = Icons.Rounded.Add, height = 44.dp)
        a.lastConversationId?.let { last ->
            BrainButton(stringResource(Res.string.panel_agent_continue), onClick = { dismiss(); ctx.controller.open(last) }, filled = false, icon = Icons.Rounded.History, height = 44.dp)
        }
    }
}
