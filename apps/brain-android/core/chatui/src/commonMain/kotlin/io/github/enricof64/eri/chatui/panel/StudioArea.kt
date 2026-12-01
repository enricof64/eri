// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.panel

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.OpenInBrowser
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.panel_nav_studio
import io.github.enricof64.eri.chatui.resources.panel_studio_agents
import io.github.enricof64.eri.chatui.resources.panel_studio_empty
import io.github.enricof64.eri.chatui.resources.panel_studio_off
import io.github.enricof64.eri.chatui.resources.panel_studio_open_web
import io.github.enricof64.eri.chatui.resources.panel_studio_sources
import io.github.enricof64.eri.chatui.resources.panel_studio_sub
import io.github.enricof64.eri.chatui.resources.panel_studio_tools
import io.github.enricof64.eri.shared.automation.McpServer
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Studio» (where agents are built): with a server (or the fixture's sources) behind it, the full Agent Studio ([StudioHost], SPEC 444-448: editor,
 * publishing, sharing, versions, import / export), the same screens as Android; tool sources and skills stay on the web.
 * Without one (a fixture) the old read-only list.
 */
class StudioArea : PanelArea {
    override val id: String get() = PanelRegistry.STUDIO
    override val icon: ImageVector get() = StudioIcon

    @Composable
    override fun label(): String = stringResource(Res.string.panel_nav_studio)

    @Composable
    override fun Page(ctx: PanelContext) {
        val agentSource = ctx.backend.agentSource
        val studioSource = ctx.backend.studioSource
        if (agentSource != null && studioSource != null) { StudioHost(ctx, agentSource, studioSource, ctx.backend.repository); return }
        val c = BrainTheme.colors
        val uri = LocalUriHandler.current
        val load = rememberPanelLoad("studio") { Pair(PanelRules.galleryAgents(ctx.backend.agents()), runCatching { ctx.backend.sources() }.getOrDefault(emptyList())) }
        val web = rememberPanelLoad("web") { ctx.backend.webUrl() }
        Column(Modifier.fillMaxSize().background(c.bg)) {
            PanelPageHeader(stringResource(Res.string.panel_nav_studio), ctx.close, subtitle = stringResource(Res.string.panel_studio_sub))
            (web.state as? PanelLoad.Ok)?.value?.let { base ->
                Row(Modifier.padding(horizontal = 20.dp, vertical = 4.dp)) {
                    BrainButton(stringResource(Res.string.panel_studio_open_web), onClick = { runCatching { uri.openUri(base.trimEnd('/') + "/chat.html") } },
                        filled = false, icon = Icons.Rounded.OpenInBrowser, height = 40.dp)
                }
            }
            load.Body { (agents, sources) ->
                if (agents.isEmpty() && sources.isEmpty()) Text(stringResource(Res.string.panel_studio_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
                else LazyColumn(contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 20.dp, end = 20.dp, bottom = 28.dp, top = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (agents.isNotEmpty()) item("ah") { Overline(stringResource(Res.string.panel_studio_agents)) }
                    items(agents, key = { "a" + it.id }) { StudioAgentRow(it) }
                    if (sources.isNotEmpty()) item("sh") { Overline(stringResource(Res.string.panel_studio_sources), Modifier.padding(top = 10.dp)) }
                    items(sources, key = { "s" + it.id }) { StudioSourceRow(it) }
                }
            }
        }
    }
}

@Composable
private fun StudioAgentRow(a: ChatAgent) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        PanelBadge(PanelRules.glyph(a), a.color, 36)
        Column(Modifier.weight(1f)) {
            Text(a.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (a.description.isNotBlank()) Text(a.description, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

@Composable
private fun StudioSourceRow(s: McpServer) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(s.name.ifBlank { s.slug }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(if (s.enabled) stringResource(Res.string.panel_studio_tools, s.toolsCount) else stringResource(Res.string.panel_studio_off),
                style = BrainType.meta, color = c.t3)
        }
    }
}
