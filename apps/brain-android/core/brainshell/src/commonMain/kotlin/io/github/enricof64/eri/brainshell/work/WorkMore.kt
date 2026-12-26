// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.chat.ui.rememberToast

/**
 * The screens the project administration («Gestione») opens, which the platform draws (SPEC 620): the space's memories and
 * journal, its members and settings (Sistema → Spazi on this space). Null = the platform has none and the row is not offered.
 */
class WorkScreens(
    val memories: (@Composable (spaceId: String) -> Unit)? = null,
    val journal: (@Composable (spaceId: String) -> Unit)? = null,
    val members: (@Composable (spaceId: String) -> Unit)? = null,
)

private enum class MoreSub { MEMBERS, MEMORIES, JOURNAL }

/**
 * Gestione of the projects (SPEC 834; it was «Altro» of the Work shell): members and invitations, the space's connections and agents
 * (read-only, from /v1/integrations and /v1/agents in the space, with links to
 * the web where they are configured), each project's tracker and webhook,
 * linked folders, the calendar layer, the space's settings; the space's memories and
 * journal (SPEC §131: this view names its space, nothing global does).
 */
@Composable
fun WorkMore(vm: WorkViewModel, ui: WorkUi, space: Space, screens: WorkScreens) {
    val c = BrainTheme.colors
    val host = LocalWorkHost.current
    var sub by rememberSaveable { mutableStateOf<MoreSub?>(null) }
    LaunchedEffect(space.id) { vm.loadAltro() }
    if (sub == MoreSub.MEMORIES || sub == MoreSub.JOURNAL) {
        Column(Modifier.fillMaxSize()) {
            IconButton(onClick = { sub = null }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_back), tint = c.t1)
            }
            Column(Modifier.weight(1f)) {
                if (sub == MoreSub.MEMORIES) screens.memories?.invoke(space.id) else screens.journal?.invoke(space.id)
            }
        }
        return
    }
    if (sub == MoreSub.MEMBERS) {
        // Sistema → Spazi, opened on this space: members, invitations, projects, connections, settings
        Column(Modifier.fillMaxSize()) {
            IconButton(onClick = { sub = null }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_back), tint = c.t1)
            }
            Column(Modifier.weight(1f)) { screens.members?.invoke(space.id) }
        }
        return
    }
    val projects = ui.projects.data.orEmpty()
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 8.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        if (screens.members != null) item {
            BrainCard(onClick = { sub = MoreSub.MEMBERS }) {
                MoreRow(stringResource(Res.string.work_more_members), stringResource(Res.string.work_more_members_hint, ui.members.size))
            }
        }
        if (screens.memories != null) item {
            BrainCard(onClick = { sub = MoreSub.MEMORIES }) {
                MoreRow(stringResource(Res.string.work_more_memories), stringResource(Res.string.work_more_memories_hint, space.name, assistantLabel()))
            }
        }
        if (screens.journal != null) item {
            BrainCard(onClick = { sub = MoreSub.JOURNAL }) {
                MoreRow(stringResource(Res.string.work_more_journal), stringResource(Res.string.work_more_journal_hint, space.name))
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_more_forges)) {
                projects.filter { it.hasRepo }.forEach { p ->
                    val tr = ui.trackers[p.id]
                    val wh = ui.webhooks[p.id]
                    val first = tr?.trackers?.firstOrNull()
                    val state = when {
                        tr == null -> null
                        tr.trackers.isEmpty() -> stringResource(Res.string.work_tracker_none)
                        WorkRules.str(first, "paused_reason") != null -> stringResource(Res.string.work_tracker_paused, WorkRules.str(first, "paused_reason")!!)
                        WorkRules.str(first, "last_error") != null -> stringResource(Res.string.work_tracker_error, WorkRules.str(first, "last_error")!!)
                        !tr.syncEnabled -> stringResource(Res.string.work_tracker_off)
                        else -> stringResource(Res.string.work_tracker_on)
                    }
                    val hook = when {
                        wh == null -> null
                        wh.configured && wh.installed -> stringResource(Res.string.work_webhook_on, wh.deliveries ?: 0)
                        wh.configured -> stringResource(Res.string.work_webhook_manual)
                        else -> stringResource(Res.string.work_webhook_off)
                    }
                    Column(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
                        Text(p.name, style = BrainType.body, color = c.t1)
                        Text(listOfNotNull(state, hook).joinToString(" · ").ifBlank { "…" }, style = BrainType.meta, color = c.t3)
                    }
                }
                Text(stringResource(Res.string.work_more_forges_hint), style = BrainType.meta, color = c.t3)
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_more_folders)) {
                if (projects.isEmpty()) Text(stringResource(Res.string.work_projects_none), style = BrainType.bodySmall, color = c.t2)
                projects.forEach { p ->
                    val links = projectLinks(p)
                    val note = WorkRules.folder(links, "note_folder")
                    val nc = WorkRules.folder(links, "nextcloud_folder")
                    Column(Modifier.fillMaxWidth().padding(vertical = 6.dp)) {
                        Text(p.name, style = BrainType.body, color = c.t1)
                        Text(
                            listOf(
                                stringResource(Res.string.work_ptab_notes) + ": " + (note ?: "—"),
                                stringResource(Res.string.work_ptab_docs) + ": " + (nc ?: "—"),
                            ).joinToString(" · "),
                            style = BrainType.meta, color = c.t3,
                        )
                    }
                }
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_more_agents)) {
                val agents = ui.spaceAgents
                when {
                    agents == null -> Text(stringResource(Res.string.work_more_loading), style = BrainType.bodySmall, color = c.t2)
                    agents.isEmpty() -> Text(stringResource(Res.string.work_more_agents_none), style = BrainType.bodySmall, color = c.t2)
                    else -> agents.forEach { a ->
                        Text("${a.emoji?.takeIf { it.isNotBlank() }?.let { "$it " } ?: ""}${a.name}".trim(), style = BrainType.body, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))
                    }
                }
                Spacer(Modifier.height(6.dp))
                Text(stringResource(Res.string.work_more_agents_hint, ui.held.size), style = BrainType.meta, color = c.t3)
                val webPath = IntegrationsUi.link(ui.spaceIntegrations?.webBase, IntegrationsUi.studioPath("agents", null, space.id))
                if (webPath != null) {
                    Spacer(Modifier.height(6.dp))
                    Row(Modifier.fillMaxWidth().clickable { host.openWeb(webPath, httpsOnly = true) }.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(Res.string.work_more_manage_web), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                        Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
                    }
                }
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_more_space_links)) {
                val spaceItems = ui.spaceIntegrations?.items?.filter { it.kind == "space" }.orEmpty()
                when {
                    ui.spaceIntegrations == null -> Text(stringResource(Res.string.work_more_loading), style = BrainType.bodySmall, color = c.t2)
                    spaceItems.isEmpty() -> Text(stringResource(Res.string.work_more_space_links_none), style = BrainType.bodySmall, color = c.t2)
                    else -> spaceItems.forEach { item ->
                        val link = IntegrationsUi.link(ui.spaceIntegrations?.webBase, item.webPath ?: IntegrationsUi.settingsPath("spazi", space.id))
                        Column(Modifier.fillMaxWidth().then(if (link != null) Modifier.clickable { host.openWeb(link, httpsOnly = true) } else Modifier).padding(vertical = 6.dp)) {
                            Text(item.name, style = BrainType.body, color = c.t1)
                            Text("${IntegrationsUi.stateLabel(item.state)} · Configurato in ${IntegrationsUi.placeLabel(item.route) ?: "web"}", style = BrainType.meta, color = c.t3)
                        }
                    }
                }
                if (ui.spaceIntegrations?.webBase != null) {
                    Spacer(Modifier.height(6.dp))
                    Row(Modifier.fillMaxWidth().clickable {
                        IntegrationsUi.link(ui.spaceIntegrations?.webBase, IntegrationsUi.settingsPath("spazi", space.id))?.let { host.openWeb(it, httpsOnly = true) }
                    }.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(stringResource(Res.string.work_more_configure_web), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                        Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
                    }
                }
            }
        }
        item {
            BrainCard {
                MoreRow(stringResource(Res.string.work_more_calendar), stringResource(Res.string.work_more_calendar_hint))
            }
        }
        if (screens.members != null) item {
            BrainCard(onClick = { sub = MoreSub.MEMBERS }) {
                MoreRow(stringResource(Res.string.work_more_settings), stringResource(Res.string.work_more_settings_hint))
            }
        }
    }
}

@Composable
private fun MoreRow(title: String, hint: String) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().heightIn(min = 44.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = BrainType.cardTitle, color = c.t1)
            Text(hint, style = BrainType.meta, color = c.t3)
        }
        Icon(Icons.Rounded.ChevronRight, null, tint = c.t3)
    }
}
