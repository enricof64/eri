package io.github.enricof64.eri.ui.work

import android.widget.Toast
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.ui.profile.openWeb
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.sections.JournalScreen
import io.github.enricof64.eri.ui.sections.MemoriesScreen
import io.github.enricof64.eri.ui.sections.MoreScreen
import io.github.enricof64.eri.ui.spaces.SpacesScreen
import io.github.enricof64.eri.ui.spaces.SpacesViewModel
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.nav.AppSection

/**
 * ERI in Lavoro (mockup «ERI»): pick the project, shared or private, write;
 * the conversation continues in ERI Chat inside the work space (the turn,
 * its memory and its tools are the space's, SPEC §53). The project's recent
 * chats are one tap away.
 */
@Composable
fun WorkEri(vm: WorkViewModel, ui: WorkUi, space: Space) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val projects = ui.projects.data.orEmpty()
    var pid by rememberSaveable(space.id) { mutableStateOf(projects.firstOrNull()?.id) }
    LaunchedEffect(projects) { if (pid == null || projects.none { it.id == pid }) pid = projects.firstOrNull()?.id }
    LaunchedEffect(pid) { pid?.let { if (ui.hubs[it] == null) vm.openProject(it) } }
    var shared by rememberSaveable { mutableStateOf(0) }
    var text by rememberSaveable { mutableStateOf("") }
    val missing = stringResource(Res.string.work_chat_app_missing)
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 8.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        item {
            BrainCard {
                Overline(stringResource(Res.string.work_f_project))
                Spacer(Modifier.height(6.dp))
                if (projects.isEmpty()) Text(stringResource(Res.string.work_projects_none), style = BrainType.bodySmall, color = c.t2)
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    projects.forEach { p -> BrainChip(p.name, p.id == pid, { pid = p.id }, Modifier.heightIn(min = 44.dp).padding(vertical = 6.dp)) }
                }
                Spacer(Modifier.height(8.dp))
                BrainSegmented(listOf(stringResource(Res.string.work_shared), stringResource(Res.string.work_private)), shared, { shared = it })
                Spacer(Modifier.height(10.dp))
                OutlinedTextField(text, { text = it }, Modifier.fillMaxWidth(), minLines = 2, label = { Text(stringResource(Res.string.work_eri_compose, space.name)) })
                Spacer(Modifier.height(8.dp))
                BrainButton(stringResource(Res.string.work_eri_send), {
                    val ok = WorkHandoff.newChat(ctx, space.id, pid, if (shared == 0) "project" else "private", text.trim())
                    if (ok) text = "" else Toast.makeText(ctx, missing, Toast.LENGTH_SHORT).show()
                }, enabled = pid != null, height = 44.dp, modifier = Modifier.fillMaxWidth())
            }
        }
        val chats = pid?.let { ui.hubs[it]?.data?.sections?.chats?.conversations }.orEmpty()
        if (chats.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_recent_chats)) {
                chats.take(6).forEach { ch ->
                    LinkRow(ch.title.ifBlank { "…" }, if (ch.visibility == "private") stringResource(Res.string.work_private) else stringResource(Res.string.work_shared), c.lilac) {
                        if (!WorkHandoff.chat(ctx, ch.id)) Toast.makeText(ctx, missing, Toast.LENGTH_SHORT).show()
                    }
                }
            }
        }
        item { Text(stringResource(Res.string.work_eri_scope_hint, space.name), style = BrainType.meta, color = c.t3) }
    }
}

private enum class MoreSub { MEMBERS, MEMORIES, JOURNAL, SECTIONS }

/**
 * Altro in Lavoro: members and invitations, the space's connections and agents
 * (read-only, from /v1/integrations and /v1/agents in the space, with links to
 * the web where they are configured), each project's tracker and webhook,
 * linked folders, the calendar layer, Lavoro settings; the space's memories and
 * journal (SPEC §131: this view names its space, nothing global does), the
 * personal sections ([onSection]) and «Torna a Personale» (the lens off, [onPersonal]).
 */
@Composable
fun WorkMore(vm: WorkViewModel, ui: WorkUi, space: Space, onSection: (AppSection) -> Unit, onPersonal: () -> Unit) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val app = ctx.container
    var sub by rememberSaveable { mutableStateOf<MoreSub?>(null) }
    LaunchedEffect(space.id) { vm.loadAltro() }
    if (sub == MoreSub.SECTIONS) {
        Column(Modifier.fillMaxSize()) {
            IconButton(onClick = { sub = null }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_back), tint = c.t1)
            }
            Column(Modifier.weight(1f)) { MoreScreen(onPick = { sub = null; onSection(it) }) }
        }
        return
    }
    if (sub == MoreSub.MEMORIES || sub == MoreSub.JOURNAL) {
        Column(Modifier.fillMaxSize()) {
            IconButton(onClick = { sub = null }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_back), tint = c.t1)
            }
            Column(Modifier.weight(1f)) {
                if (sub == MoreSub.MEMORIES) MemoriesScreen(space = space.id) else JournalScreen(space = space.id)
            }
        }
        return
    }
    if (sub == MoreSub.MEMBERS) {
        // Sistema → Spazi, opened on this space: members, invitations, projects, connections, settings
        val svm = viewModel { SpacesViewModel(app) }
        LaunchedEffect(space.id) { svm.controller.open(space.id) }
        Column(Modifier.fillMaxSize()) {
            IconButton(onClick = { svm.controller.close(); sub = null }) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_back), tint = c.t1)
            }
            Column(Modifier.weight(1f)) { SpacesScreen() }
        }
        return
    }
    val projects = ui.projects.data.orEmpty()
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 8.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        item {
            BrainCard(onClick = { sub = MoreSub.MEMBERS }) {
                MoreRow(stringResource(Res.string.work_more_members), stringResource(Res.string.work_more_members_hint, ui.members.size))
            }
        }
        item {
            BrainCard(onClick = { sub = MoreSub.MEMORIES }) {
                MoreRow(stringResource(Res.string.work_more_memories), stringResource(Res.string.work_more_memories_hint, space.name))
            }
        }
        item {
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
                    Row(Modifier.fillMaxWidth().clickable { ctx.openWeb(webPath) }.padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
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
                        Column(Modifier.fillMaxWidth().then(if (link != null) Modifier.clickable { ctx.openWeb(link) } else Modifier).padding(vertical = 6.dp)) {
                            Text(item.name, style = BrainType.body, color = c.t1)
                            Text("${IntegrationsUi.stateLabel(item.state)} · Configurato in ${IntegrationsUi.placeLabel(item.route) ?: "web"}", style = BrainType.meta, color = c.t3)
                        }
                    }
                }
                if (ui.spaceIntegrations?.webBase != null) {
                    Spacer(Modifier.height(6.dp))
                    Row(Modifier.fillMaxWidth().clickable {
                        IntegrationsUi.link(ui.spaceIntegrations?.webBase, IntegrationsUi.settingsPath("spazi", space.id))?.let { ctx.openWeb(it) }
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
        item {
            BrainCard(onClick = { sub = MoreSub.MEMBERS }) {
                MoreRow(stringResource(Res.string.work_more_settings), stringResource(Res.string.work_more_settings_hint))
            }
        }
        // SPEC §131: no section disappears in Lavoro — the personal ones open here
        item {
            BrainCard(onClick = { sub = MoreSub.SECTIONS }) {
                MoreRow(stringResource(Res.string.work_more_personal), stringResource(Res.string.work_more_personal_hint))
            }
        }
        item {
            BrainButton(stringResource(Res.string.space_back_to_personal), onPersonal, height = 48.dp, modifier = Modifier.fillMaxWidth())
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
