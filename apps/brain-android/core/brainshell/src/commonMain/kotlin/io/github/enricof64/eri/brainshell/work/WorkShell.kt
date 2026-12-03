// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.sections.SnackMessage

/** A ticket asked from outside (a notification's `brain://work/…/tickets/<id>`); `nonce` = twice counts twice. */
data class WorkTicketRequest(val ticketId: String, val spaceId: String? = null, val nonce: Long = workStamp())

/** A project asked from outside (a deep link `brain://work/…/projects/<id>`); `nonce` = twice counts twice. */
data class WorkProjectRequest(val projectId: String, val spaceId: String? = null, val nonce: Long = workStamp(), val tab: ProjectTab = ProjectTab.PANORAMICA)

private val WorkSaver = listSaver<WorkState, String>(save = { WorkNav.save(it) }, restore = { WorkNav.restore(it) })

/**
 * Progetti (SPEC 834): the projects, tickets and project administration of the person's work spaces, a normal section of
 * ERI Brain (it was the body of the «Lavoro» shell; the shell, its bottom bar, its mode switch and the «ERI Work» launcher icon
 * are gone). Views: Panoramica · Progetti · Ticket · Gestione, as chips on top. Panoramica, Progetti and Ticket read EVERY work
 * space of the person ([WorkMerge]); a project or a ticket opens in its own space; Gestione is one space's, picked with chips
 * only with two or more (§95.10). The frame (bottom bar, avatar, ERI) is the app's own.
 */
@Composable
fun WorkShell(
    app: BrainServices,
    spaces: List<Space>,
    ticketRequest: WorkTicketRequest? = null,
    projectRequest: WorkProjectRequest? = null,
    screens: WorkScreens = WorkScreens(),
    /** DEBUG SEAM (iOS `-eriDevWorkTab`): the tab shown first. */
    initialTab: WorkTab = WorkTab.OGGI,
    /** The view model of a work space: Android's keeps it across a rotation (`viewModel(key)`), the default lives as long as the section. */
    viewModelFor: @Composable (spaceId: String) -> WorkViewModel = { id -> remember(app, id) { WorkViewModel(app, id) } },
) {
    if (spaces.isEmpty()) return
    val errors = rememberWorkErrorTexts()
    val vms = spaces.map { s -> key(s.id) { viewModelFor(s.id) } }
    val uis = vms.map { v -> key(v.spaceId) { v.describe = errors::of; v.state.collectAsStateWithLifecycle().value } }
    val merged = WorkMerge.merge(vms.map { it.spaceId }.zip(uis))
    var nav by rememberSaveable(stateSaver = WorkSaver) { mutableStateOf(WorkState(tab = initialTab)) }
    /** Gestione with two or more work spaces: the one shown (null = the first). */
    var picked by rememberSaveable { mutableStateOf<String?>(null) }
    val primary = spaces.first()
    val many = spaces.size > 1
    fun spaceFor(id: String?): String = id?.let { merged.spaceOf[it] } ?: primary.id
    val focus = (nav.space ?: picked)?.let { id -> spaces.firstOrNull { it.id == id } } ?: primary
    val focusIndex = vms.indexOfFirst { it.spaceId == focus.id }.coerceAtLeast(0)
    val vm = vms[focusIndex]
    val ui = uis[focusIndex]
    val primaryVm = vms.first()
    fun vmOf(id: String?): WorkViewModel = vms.firstOrNull { it.spaceId == id } ?: primaryVm
    LaunchedEffect(ticketRequest) { ticketRequest?.let { nav = WorkNav.openTicket(nav, it.ticketId, it.spaceId ?: spaceFor(it.ticketId)) } }
    LaunchedEffect(projectRequest) { projectRequest?.let { nav = WorkNav.openProject(nav, it.projectId, it.tab, space = it.spaceId ?: spaceFor(it.projectId)) } }
    LaunchedEffect(spaces.map { it.id }) { vms.forEach { it.refreshToday() } }
    if (WorkNav.back(nav) != null) PlatformBackHandler { WorkNav.back(nav)?.let { nav = it } }
    vms.forEachIndexed { i, v -> key(v.spaceId) { SnackMessage(uis[i].message, v::consumeMessage) } }

    val host = LocalWorkHost.current
    val openTicket: (String) -> Unit = { ref -> nav = WorkNav.openTicket(nav, ref, spaceFor(ref)) }
    val openProject: (String) -> Unit = { pid -> nav = WorkNav.openProject(nav, pid, space = spaceFor(pid)) }
    val listName = if (many) stringResource(Res.string.work_tab_projects) else primary.name

    Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val project = nav.project?.let { pid -> ui.projects.data?.firstOrNull { it.id == pid } }
        val (kicker, title) = when {
            nav.project != null -> stringResource(Res.string.work_project_kicker) to (project?.name ?: ui.hubs[nav.project]?.data?.project?.name ?: "…")
            nav.tab == WorkTab.OGGI -> todayKicker(listName) to stringResource(Res.string.work_tab_today)
            nav.tab == WorkTab.PROGETTI -> listName to stringResource(Res.string.work_tab_projects)
            nav.tab == WorkTab.TICKET -> listName to stringResource(Res.string.work_tab_tickets)
            else -> focus.name to stringResource(Res.string.work_tab_more)
        }
        val back: (() -> Unit)? = if (nav.project != null) ({ nav = WorkNav.back(nav.copy(ticket = null)) ?: nav }) else null
        ProjectsTopBar(kicker, title, onBack = back)
        if (nav.project == null) ProjectsTabs(nav.tab, ticketBadge = merged.mine.data?.size ?: 0, heldBadge = merged.held.size) { nav = WorkNav.go(nav, it) }
        AnimatedContent(
            targetState = ProjectSections.contentKey(nav),
            transitionSpec = { fadeIn() togetherWith fadeOut() },
            label = "projects",
            modifier = Modifier.weight(1f).fillMaxWidth(),
        ) { st ->
            val pid = st.project
            val tab = st.tab
            when {
                pid != null -> ProjectPage(vm, ui, focus, pid, nav.projectTab, onTab = { nav = WorkNav.projectTab(nav, it) }, onTicket = { nav = WorkNav.openTicket(nav, it) })
                tab == WorkTab.OGGI -> WorkToday(primaryVm, merged, primary, onTicket = openTicket,
                    // «Ask ERI»: a new chat in ERI Chat, in the first work space (the project is chosen there)
                    onEri = { host.newChat(primary.id, null, "project", null) }, onProject = openProject,
                    vmFor = { id -> vmOf(spaceFor(id)) }, allSpaces = many)
                tab == WorkTab.PROGETTI -> WorkProjects(primaryVm, merged, primary, onOpen = openProject,
                    spaceLabel = { id -> if (many) spaces.firstOrNull { it.id == merged.spaceOf[id] }?.name else null })
                tab == WorkTab.TICKET -> WorkTickets(primaryVm, merged, primary, onTicket = openTicket,
                    vmFor = { projectId -> vmOf(spaceFor(projectId)) }, refreshAll = { vms.forEach { it.refreshAllOpen() } })
                else -> Column(Modifier.fillMaxSize()) {
                    if (many) WorkSpaceChips(spaces, focus.id) { picked = it }
                    Box(Modifier.weight(1f)) { WorkMore(vm, ui, focus, screens) }
                }
            }
        }
    }
    nav.ticket?.let { ref ->
        TicketSheet(vm, ui, focus, ref, onDismiss = { nav = nav.copy(ticket = null); vm.closeTicket() })
    }
}

/** The four views, as chips (the app's bottom bar is the shell's, not Progetti's). */
@Composable
private fun ProjectsTabs(selected: WorkTab, ticketBadge: Int, heldBadge: Int, onSelect: (WorkTab) -> Unit) {
    val label = mapOf(
        WorkTab.OGGI to stringResource(Res.string.work_tab_today),
        WorkTab.PROGETTI to stringResource(Res.string.work_tab_projects),
        WorkTab.TICKET to stringResource(Res.string.work_tab_tickets) + if (ticketBadge > 0) " $ticketBadge" else "",
        WorkTab.ALTRO to stringResource(Res.string.work_tab_more) + if (heldBadge > 0) " $heldBadge" else "",
    )
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 2.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        WorkTab.entries.forEach { t -> BrainChip(label.getValue(t), selected = t == selected, onClick = { onSelect(t) }, modifier = Modifier.height(44.dp).padding(vertical = 6.dp)) }
    }
}

/** The work space Gestione shows, with two or more (SPEC §95.10: names only then). */
@Composable
private fun WorkSpaceChips(spaces: List<Space>, selected: String, onPick: (String) -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        spaces.forEach { s -> BrainChip(s.name, selected = s.id == selected, onClick = { onPick(s.id) }, modifier = Modifier.height(44.dp).padding(vertical = 6.dp)) }
    }
}

/** Kicker (mono, uppercase) + title; a back arrow on a project page. */
@Composable
private fun ProjectsTopBar(kicker: String, title: String, onBack: (() -> Unit)?) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(start = if (onBack != null) 6.dp else 20.dp, end = 14.dp, top = 10.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (onBack != null) IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.work_back), tint = c.t1)
        }
        Column(Modifier.weight(1f)) {
            Overline(kicker)
            Text(title, style = BrainType.screenTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
