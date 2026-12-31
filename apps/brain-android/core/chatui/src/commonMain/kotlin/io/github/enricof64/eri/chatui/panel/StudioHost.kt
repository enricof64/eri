// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.automation.ApiAutomationSource
import io.github.enricof64.eri.chat.automation.McpViewModel
import io.github.enricof64.eri.chat.data.AgentSource
import io.github.enricof64.eri.chat.studio.SharedAccounts
import io.github.enricof64.eri.chat.studio.StudioSource
import io.github.enricof64.eri.chat.studio.StudioViewModel
import io.github.enricof64.eri.chat.ui.AgentStudioHooks
import io.github.enricof64.eri.chat.ui.McpScreen
import io.github.enricof64.eri.chat.ui.StudioPage
import io.github.enricof64.eri.chat.ui.StudioPlatform
import io.github.enricof64.eri.chat.ui.StudioPasteImportDialog
import io.github.enricof64.eri.chat.ui.StudioShareExportDialog
import io.github.enricof64.eri.chat.ui.StudioSkillsPanel
import io.github.enricof64.eri.chat.ui.rememberAgentStudio
import io.github.enricof64.eri.chat.ui.studioLang
import io.github.enricof64.eri.chatui.rememberChatErrorTexts
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.panel_studio_open_web
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/**
 * The parts of the Agent Studio that are the phone's on iOS (SPEC 635): the export goes out through the share sheet, the
 * import is a pasted text, and the skills panel needs a server ([repository] null = the fixture: no Skills tab).
 */
class PanelStudioPlatform(private val repository: BrainRepository?, private val profileId: String?) : StudioPlatform {
    val hasSkills: Boolean get() = repository != null

    @Composable
    override fun StudioSkills() { repository?.let { StudioSkillsPanel(it, profileId) } }

    @Composable
    override fun StudioExportDialog(agentName: String, fileName: String, text: String, onDismiss: () -> Unit) =
        StudioShareExportDialog(agentName, fileName, text, onDismiss)

    @Composable
    override fun StudioImportDialog(busy: Boolean, onDismiss: () -> Unit, onImport: (String) -> Unit) =
        StudioPasteImportDialog(busy, onDismiss, onImport)
}

/** iOS has no toast: a notice is a line at the bottom of the page that goes away by itself (or on a tap). */
class PanelNotice {
    var text by mutableStateOf<String?>(null)
}

@Composable
fun rememberPanelNotice(): PanelNotice = remember { PanelNotice() }

@Composable
fun PanelNoticeLine(notice: PanelNotice, modifier: Modifier = Modifier) {
    val n = notice.text ?: return
    LaunchedEffect(n) { delay(3500); if (notice.text == n) notice.text = null }
    Text(n, style = BrainType.meta, color = BrainTheme.colors.t1,
        modifier = modifier.padding(24.dp).clip(RoundedCornerShape(Radii.row)).background(BrainTheme.colors.s2)
            .clickable { notice.text = null }.padding(horizontal = 14.dp, vertical = 10.dp))
}

/** «Belongs to» of a new agent: the shared accounts of the profile, none inside a work space (Android's rule). */
@Composable
internal fun rememberSharedAccounts(repository: BrainRepository?): List<String> {
    val profile = repository?.profiles?.state?.collectAsState()?.value
    val spaces = repository?.spaces?.state?.collectAsState()?.value
    val active = profile?.active
    return remember(active?.id, active?.scope, active?.userId, spaces) {
        active?.let { p -> SharedAccounts.of(p.scope, p.userId, spaces?.get(p.id)?.let { SpaceRules.activeWork(it) } != null) }.orEmpty()
    }
}

/** The view models of the agents and the Studio over [agents] / [studio], their scopes cancelled when the page leaves. */
@Composable
internal fun rememberAgentsAndStudio(
    agents: AgentSource,
    studio: StudioSource?,
    autonomyCache: io.github.enricof64.eri.chat.data.AutonomyCache = io.github.enricof64.eri.chat.data.NoAutonomyCache,
): Pair<AgentsViewModel, StudioViewModel?> {
    val errors = rememberChatErrorTexts()
    val errorsNow by rememberUpdatedState(errors)
    val agentsVm = remember(agents) { AgentsViewModel(agents, autonomyCache) { e -> errorsNow.text(e) } }
    val studioVm = remember(studio) { studio?.let { s -> StudioViewModel(s) { e -> errorsNow.text(e) } } }
    DisposableEffect(agentsVm, studioVm) { onDispose { agentsVm.viewModelScope.cancel(); studioVm?.viewModelScope?.cancel() } }
    return agentsVm to studioVm
}

/**
 * The Agent Studio on iOS (SPEC 444-448, 630): the same page, editor, dialogs and orchestration as Android's `ChatHome`
 * ([rememberAgentStudio]) over the server's API, or over the fixture's in memory. SPEC 502: the «Tools» tab (the tool
 * sources, MCP) and the «Skills» tab need a server, so the fixture has neither. «Open Studio on the web» stays below the page.
 */
@Composable
fun StudioHost(ctx: PanelContext, agentSource: AgentSource, studioSource: StudioSource, repository: BrainRepository?) {
    val (agentsVm, studioVm) = rememberAgentsAndStudio(agentSource, studioSource, ctx.autonomyCache)
    requireNotNull(studioVm)
    val errors = rememberChatErrorTexts()
    val errorsNow by rememberUpdatedState(errors)
    // SPEC 502: the tool sources (MCP) of the Studio's «Tools» tab, the same view model and API as Android
    val mcpVm = remember(repository) { repository?.let { r -> McpViewModel(ApiAutomationSource(r)) { e -> errorsNow.text(e) } } }
    DisposableEffect(mcpVm) { onDispose { mcpVm?.viewModelScope?.cancel() } }
    val profileId = repository?.profiles?.state?.collectAsState()?.value?.active?.id
    val platform = remember(repository, profileId) { PanelStudioPlatform(repository, profileId) }
    val lang = remember { studioLang() }
    val ags by agentsVm.state.collectAsState()
    val sts by studioVm.state.collectAsState()
    val notice = rememberPanelNotice()
    // the one collector of the notices (the studio host shows them, never twice)
    LaunchedEffect(agentsVm) { agentsVm.notices.collect { notice.text = it } }
    LaunchedEffect(studioVm) { studioVm.notices.collect { notice.text = it } }

    val studio = rememberAgentStudio(
        agentsVm, studioVm, rememberSharedAccounts(repository), toast = { notice.text = it },
        hooks = AgentStudioHooks(onChat = { a ->
            agentsVm.markUsed(a)
            ctx.controller.newChat(null, a.id, a.name)
            ctx.close()
        }),
    )
    val uri = LocalUriHandler.current
    val web = rememberPanelLoad("web") { ctx.backend.webUrl() }
    LaunchedEffect(ctx.devStep, ags.loaded) { ctx.devStep?.takeIf { ags.loaded }?.let { studio.devStep(it, ags.agents) } }

    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        Column(Modifier.fillMaxSize()) {
            val actions = studio.studioActions(onClose = ctx.close)
            StudioPage(
                tab = studio.tab, agents = ags, studio = sts, actions = actions,
                sources = mcpVm?.let { m ->
                    {
                        McpScreen(
                            m, onClose = actions.onClose, onNotice = actions.onNotice, embedded = true,
                            agents = ags.agents, onMakeAgent = actions.onMakeAgent, integrations = sts.integrations, lang = lang,
                        )
                    }
                },
                skills = if (platform.hasSkills) ({ platform.StudioSkills() }) else null,
                modifier = Modifier.weight(1f),
            )
            (web.state as? PanelLoad.Ok)?.value?.let { base ->
                Row(Modifier.padding(horizontal = 20.dp, vertical = 8.dp)) {
                    BrainButton(stringResource(Res.string.panel_studio_open_web), onClick = { runCatching { uri.openUri(base.trimEnd('/') + "/chat.html") } },
                        filled = false, icon = Icons.Rounded.OpenInBrowser, height = 40.dp)
                }
            }
        }
        PanelNoticeLine(notice, Modifier.align(Alignment.BottomCenter))
    }
    studio.Dialogs()
    studio.FileDialogs(platform)
}
