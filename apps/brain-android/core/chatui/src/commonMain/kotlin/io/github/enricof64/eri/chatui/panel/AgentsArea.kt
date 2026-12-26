// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalUriHandler
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.agents.GalleryPick
import io.github.enricof64.eri.chat.agents.CrewsViewModel
import io.github.enricof64.eri.chat.agents.RosterViewModel
import io.github.enricof64.eri.chat.data.ApiCrewSource
import io.github.enricof64.eri.chat.data.NoCrewSource
import io.github.enricof64.eri.chat.ui.CrewsActions
import io.github.enricof64.eri.chat.ui.CrewsScreen
import io.github.enricof64.eri.chat.ui.AgentGalleryActions
import io.github.enricof64.eri.chat.ui.AgentGalleryPage
import io.github.enricof64.eri.chat.ui.AgentHomeActions
import io.github.enricof64.eri.chat.ui.AgentHomeScreen
import io.github.enricof64.eri.chat.ui.AgentStudioHooks
import io.github.enricof64.eri.chat.ui.ProposalsScreen
import io.github.enricof64.eri.chat.ui.RosterActions
import io.github.enricof64.eri.chat.ui.RosterScreen
import io.github.enricof64.eri.chat.ui.rememberAgentStudio
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.proposals.ProposalsModel
import io.github.enricof64.eri.chatui.rememberChatErrorTexts
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_reply_assistant
import io.github.enricof64.eri.chatui.resources.panel_agents_empty
import io.github.enricof64.eri.chatui.resources.panel_nav_agents
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.cancel
import org.jetbrains.compose.resources.stringResource

/** What the Agents page shows instead of the gallery: the live roster, the proposals inbox (SPEC §425, §423). */
private enum class AgentsSub { ROSTER, PROPOSALS, CREWS }

/**
 * «Agents» (SPEC 635): the gallery of Android (`AgentGalleryPage`: search, recent, hidden, the card menu, «resume the last
 * chat»), the builder and its dialogs (`AgentStudio`), the live roster with the agents' home pages and the proposals
 * inbox, all the shared screens over [PanelBackend.agentSource]. Roster and inbox appear only when the server's catalogue
 * says so (never inferred).
 */
class AgentsArea : PanelArea {
    override val id: String get() = PanelRegistry.AGENTS
    override val icon: ImageVector get() = AgentsIcon

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_agents)

    @Composable
    override fun Page(ctx: PanelContext) {
        val source = ctx.backend.agentSource
        if (source == null) {
            Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
                PanelPageHeader(stringResource(Res.string.panel_nav_agents), ctx.close)
                Text(stringResource(Res.string.panel_agents_empty), style = BrainType.body, color = BrainTheme.colors.t3, modifier = Modifier.padding(Space.xl))
            }
            return
        }
        val (agentsVm, studioVm) = rememberAgentsAndStudio(source, ctx.backend.studioSource, ctx.autonomyCache)
        val errors = rememberChatErrorTexts()
        val errorsNow by rememberUpdatedState(errors)
        val rosterVm = remember(source) { RosterViewModel(source) { e -> errorsNow.text(e) } }
        DisposableEffect(rosterVm) { onDispose { rosterVm.viewModelScope.cancel() } }
        // brain-assist SPEC §854: crews, offered only when the catalogue says so
        val crewsVm = remember(ctx.backend.repository) {
            CrewsViewModel(ctx.backend.repository?.let { ApiCrewSource(it) } ?: NoCrewSource, describe = { e -> errorsNow.text(e) })
        }
        DisposableEffect(crewsVm) { onDispose { crewsVm.viewModelScope.cancel() } }
        val scope = rememberCoroutineScope()
        val gate = ctx.controller.deviceGate
        val proposals = remember(ctx.backend.proposals, gate) { ctx.backend.proposals?.let { ProposalsModel(it, scope, gate) } }
        val ags by agentsVm.state.collectAsState()
        val rs by rosterVm.state.collectAsState()
        val crewState by crewsVm.state.collectAsState()
        val assistantName = stringResource(Res.string.chat_reply_assistant)
        val uri = LocalUriHandler.current
        val web = rememberPanelLoad("web") { ctx.backend.webUrl() }
        val notice = rememberPanelNotice()
        LaunchedEffect(agentsVm) { agentsVm.notices.collect { notice.text = it } }
        LaunchedEffect(studioVm) { studioVm?.notices?.collect { notice.text = it } }
        LaunchedEffect(rosterVm) { rosterVm.notices.collect { notice.text = it } }
        LaunchedEffect(crewsVm) { crewsVm.notices.collect { notice.text = it } }
        // «Resume the last chat»: the person's choice, kept on the device between visits (Android keeps it in its preferences)
        var resume by remember(ctx.galleryResume) { mutableStateOf(ctx.galleryResume.get()) }
        var sub by remember { mutableStateOf<AgentsSub?>(null) }
        var rosterAgent by remember { mutableStateOf<String?>(null) }
        var proposalsAgent by remember { mutableStateOf<String?>(null) }
        // the «Needs you» card of the chat list asks for the proposals page
        val request = ctx.controller.panelRequest.collectAsState().value
        LaunchedEffect(request) {
            if (request == ChatHost.PANEL_PROPOSALS) { proposalsAgent = null; sub = AgentsSub.PROPOSALS; ctx.controller.consumePanelRequest() }
        }
        val studio = rememberAgentStudio(
            agentsVm, studioVm, rememberSharedAccounts(ctx.backend.repository), toast = { notice.text = it },
            hooks = AgentStudioHooks(onChat = { a ->
                agentsVm.markUsed(a)
                ctx.controller.newChat(null, a.id, a.name)
                ctx.close()
            }),
        )
        val autonomy = ags.autonomy
        // DEBUG SEAM (`-eriDevPanel agents:roster`, `agents:proposals`, `agents:resume`, or a step of the builder)
        LaunchedEffect(ctx.devStep, ags.loaded, autonomy) {
            val step = ctx.devStep ?: return@LaunchedEffect
            if (!ags.loaded) return@LaunchedEffect
            when (step) {
                "roster" -> if (autonomy?.roster == true) { rosterVm.refresh(); sub = AgentsSub.ROSTER }
                "roster-home" -> if (autonomy?.roster == true) { rosterVm.refresh(); rosterAgent = "a-coach"; sub = AgentsSub.ROSTER }
                "proposals" -> if (proposals != null && autonomy?.proposalsInbox == true) { proposalsAgent = null; sub = AgentsSub.PROPOSALS }
                "resume" -> resume = true
                else -> studio.devStep(step, ags.agents)
            }
        }
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            when (sub) {
                AgentsSub.ROSTER -> {
                    val open = rs.find(rosterAgent)
                    if (open == null) RosterScreen(rs, RosterActions(onClose = { sub = null }, onRetry = rosterVm::refresh, onOpen = { e -> rosterAgent = e.id }))
                    else AgentHomeScreen(open, AgentHomeActions(
                        onBack = { rosterAgent = null },
                        onOpenHome = { e -> rosterVm.openHome(e) { id -> rosterAgent = null; sub = null; ctx.controller.open(id); ctx.close() } },
                        // SPEC §423: only when the catalogue says the inbox is on (never inferred)
                        onProposals = if (proposals != null && autonomy?.proposalsInbox == true) { { e -> proposalsAgent = e.id; sub = AgentsSub.PROPOSALS } } else null,
                        onEditOnWeb = (web.state as? PanelLoad.Ok)?.value?.let { base -> { runCatching { uri.openUri(base.trimEnd('/') + "/chat.html") }; Unit } },
                    ))
                }
                AgentsSub.CREWS -> CrewsScreen(crewState, CrewsActions(onClose = { sub = null }, onRetry = crewsVm::refresh, onOpen = { c -> crewsVm.open(c.id) },
                    onBack = crewsVm::back, onConfirm = crewsVm::confirm, onRun = crewsVm::start, onDecide = crewsVm::decide, onMessage = crewsVm::message))
                AgentsSub.PROPOSALS -> if (proposals != null) ProposalsScreen(
                    proposals, proposalsAgent, onShowAll = { proposalsAgent = null },
                    onClose = { if (proposalsAgent != null) sub = AgentsSub.ROSTER else sub = null },
                )
                null -> AgentGalleryPage(
                    ags, assistantName, currentId = null, resume = resume,
                    actions = AgentGalleryActions(
                        onClose = ctx.close,
                        onPick = { a ->
                            when (val pick = AgentGallery.pick(a, resume)) {
                                is GalleryPick.Resume -> { ctx.controller.open(pick.conversationId); ctx.close() }
                                is GalleryPick.NewChat -> {
                                    a?.let { agentsVm.markUsed(it) }
                                    ctx.controller.newChat(null, pick.agentId, a?.name)
                                    ctx.close()
                                }
                            }
                        },
                        onNew = { studio.edit(null) },
                        onAction = studio::galleryAction,
                        onRetry = { agentsVm.refresh(); agentsVm.loadCatalogue() },
                        onResume = { on -> resume = on; ctx.galleryResume.set(on) },
                        // SPEC §425: only when the server says it has the roster on (never inferred)
                        onRoster = if (autonomy?.roster == true) { { rosterVm.refresh(); sub = AgentsSub.ROSTER } } else null,
                        onCrews = if (autonomy?.crews == true) { { crewsVm.back(); sub = AgentsSub.CREWS } } else null,
                        onProposals = if (proposals != null && autonomy?.proposalsInbox == true) { { proposalsAgent = null; sub = AgentsSub.PROPOSALS } } else null,
                    ),
                )
            }
            PanelNoticeLine(notice, Modifier.align(Alignment.BottomCenter))
        }
        studio.Dialogs()
        studio.FileDialogs(remember { PanelStudioPlatform(ctx.backend.repository, null) })
    }
}
