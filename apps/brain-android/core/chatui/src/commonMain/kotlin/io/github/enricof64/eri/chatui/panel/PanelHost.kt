// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.panel

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Handyman
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.ChatPanelHost
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_back
import io.github.enricof64.eri.chatui.resources.panel_artifacts_body
import io.github.enricof64.eri.chatui.resources.panel_code_body
import io.github.enricof64.eri.chatui.resources.panel_nav_artifacts
import io.github.enricof64.eri.chatui.resources.panel_nav_code
import io.github.enricof64.eri.chatui.resources.panel_nav_projects
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource

/** What an area's page gets: the chat controller (to open or start chats), the panel's server calls and how to leave. */
class PanelContext(
    val controller: ChatHost,
    val backend: PanelBackend,
    /** Back to the list. */
    val close: () -> Unit,
    /** DEBUG SEAM (`-eriDevPanel studio:edit`): what the page does once it is open, e.g. `edit`, `new`, `tab=presets`; null = nothing. */
    val devStep: String? = null,
    /** Where the agents' autonomy flags are kept between launches (the host's storage); none by default. */
    val autonomyCache: io.github.enricof64.eri.chat.data.AutonomyCache = io.github.enricof64.eri.chat.data.NoAutonomyCache,
    /** The gallery's «Resume the last chat» choice, kept between visits. */
    val galleryResume: GalleryResumePrefs = MemoryGalleryResumePrefs(),
)

/**
 * One tile of the side panel and the page it opens. The standard six are in [PanelRegistry.standard]; another module
 * (ERI Code, the Artifacts viewer) registers its own area under the same [id] and it replaces the placeholder.
 */
interface PanelArea {
    val id: String
    val icon: ImageVector

    @Composable
    fun label(): String

    @Composable
    fun Page(ctx: PanelContext)
}

/** The ordered areas of the panel. */
class PanelRegistry private constructor(val areas: List<PanelArea>) {
    fun find(id: String?): PanelArea? = areas.firstOrNull { it.id == id }

    /** The same registry with [area] in the place of the area of the same id (or appended). */
    fun with(area: PanelArea): PanelRegistry {
        val i = areas.indexOfFirst { it.id == area.id }
        return PanelRegistry(if (i >= 0) areas.toMutableList().also { it[i] = area } else areas + area)
    }

    companion object {
        const val PROJECTS = "projects"
        const val CODE = "code"
        const val ARTIFACTS = "artifacts"
        const val SCHEDULED = "scheduled"
        const val AGENTS = "agents"
        const val STUDIO = "studio"
        const val SAFETY = "safety"

        /** Projects, Code, Artifacts, Scheduled, Agents, Studio: the order of the web sidebar. Code and Artifacts are placeholders until their module registers. */
        fun standard(extra: List<PanelArea> = emptyList()): PanelRegistry =
            extra.fold(PanelRegistry(listOf(
                ProjectsArea(),
                PlaceholderArea(CODE, Icons.Rounded.Code, Res.string.panel_nav_code, Res.string.panel_code_body),
                PlaceholderArea(ARTIFACTS, Icons.Rounded.Dashboard, Res.string.panel_nav_artifacts, Res.string.panel_artifacts_body),
                SchedulesArea(),
                AgentsArea(),
                StudioArea(),
            ))) { r, a -> r.with(a) }
    }
}

/** The side panel of ERI Chat on iOS: the tile grid above the list and the page of the open area. */
class ChatPanel(
    private val controller: ChatHost,
    private val backend: PanelBackend,
    val registry: PanelRegistry = PanelRegistry.standard(),
    private val autonomyCache: io.github.enricof64.eri.chat.data.AutonomyCache = io.github.enricof64.eri.chat.data.NoAutonomyCache,
    private val galleryResume: GalleryResumePrefs = MemoryGalleryResumePrefs(),
) : ChatPanelHost {
    private var openId by mutableStateOf<String?>(null)
    private var devStep by mutableStateOf<String?>(null)

    override val pageOpen: Boolean get() = registry.find(openId) != null

    /** Opens an area's page (a dev seam and the tiles use it). `studio:edit` = the area, then a step of the page (the debug seam). */
    fun open(id: String?) {
        openId = id?.substringBefore(':')
        devStep = id?.substringAfter(':', "")?.takeIf { it.isNotBlank() }
    }

    @Composable
    override fun Tiles() {
        // another part of the app asked for a page (the «Needs you» card → the proposals): open the agents area, which reads the request
        val request = controller.panelRequest.collectAsState().value
        LaunchedEffect(request) {
            if (request == ChatHost.PANEL_PROPOSALS) open(PanelRegistry.AGENTS)
            else if (request != null && (request.startsWith(ChatHost.PANEL_PROJECT) || request.startsWith(ChatHost.PANEL_PROJECTS))) open(PanelRegistry.PROJECTS)
        }
        PanelTiles(registry.areas, onOpen = { openId = it.id })
    }

    @Composable
    override fun Page() {
        val area = registry.find(openId) ?: return
        area.Page(PanelContext(controller, backend, close = { openId = null; devStep = null }, devStep = devStep, autonomyCache = autonomyCache, galleryResume = galleryResume))
    }
}

@Composable
private fun PanelTiles(areas: List<PanelArea>, onOpen: (PanelArea) -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        areas.chunked(3).forEach { row ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                row.forEach { a -> PanelTile(a, onOpen, Modifier.weight(1f)) }
                repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
            }
        }
    }
}

@Composable
private fun PanelTile(area: PanelArea, onOpen: (PanelArea) -> Unit, modifier: Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.row)
    val label = area.label()
    Column(
        modifier.clip(shape).background(c.s1).border(BorderStroke(1.dp, c.line), shape)
            .clickable(role = Role.Button) { onOpen(area) }.padding(vertical = 10.dp),
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Icon(area.icon, null, Modifier.size(22.dp), tint = c.t1)
        Text(label, style = BrainType.meta, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, textAlign = TextAlign.Center)
    }
}

/** Top of an area's page: back arrow (and an optional action), the large title and a line under it. */
@Composable
fun PanelPageHeader(title: String, onBack: () -> Unit, subtitle: String? = null, action: (@Composable () -> Unit)? = null) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), tint = c.t1) }
            Spacer(Modifier.weight(1f))
            action?.invoke()
        }
        Column(Modifier.padding(start = 20.dp, end = 20.dp, bottom = 12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            subtitle?.let { Text(it, style = BrainType.bodySmall, color = c.t2) }
        }
    }
}

/** An honest «not here yet» page for an area another module will fill in (Code, Artifacts). */
class PlaceholderArea(
    override val id: String,
    override val icon: ImageVector,
    private val title: StringResource,
    private val body: StringResource,
) : PanelArea {
    @Composable
    override fun label(): String = stringResource(title)

    @Composable
    override fun Page(ctx: PanelContext) {
        val c = BrainTheme.colors
        Column(Modifier.fillMaxSize().background(c.bg)) {
            PanelPageHeader(stringResource(title), ctx.close)
            Column(Modifier.fillMaxWidth().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally) {
                Icon(icon, null, Modifier.size(40.dp), tint = c.t3)
                Spacer(Modifier.height(Space.md))
                Text(stringResource(body), style = BrainType.body, color = c.t2, textAlign = TextAlign.Center)
            }
        }
    }
}

internal val ProjectsIcon: ImageVector get() = Icons.Rounded.Folder
internal val SchedulesIcon: ImageVector get() = Icons.Rounded.Schedule
internal val AgentsIcon: ImageVector get() = Icons.Rounded.SmartToy
internal val StudioIcon: ImageVector get() = Icons.Rounded.Handyman
