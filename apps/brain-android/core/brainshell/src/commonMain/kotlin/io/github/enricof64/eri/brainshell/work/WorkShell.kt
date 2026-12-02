// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.outlined.ConfirmationNumber
import androidx.compose.material.icons.outlined.FolderOpen
import androidx.compose.material.icons.outlined.GridView
import androidx.compose.material.icons.outlined.WbSunny
import androidx.compose.material.icons.rounded.ConfirmationNumber
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.compose.runtime.remember
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.ui.components.BrainNavBar
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.brainshell.spaces.WorkLensToggle
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.ui.components.BrainChip
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.key
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.sections.SnackMessage

/** A ticket asked from outside (a notification's `brain://work/…/tickets/<id>`); `nonce` = twice counts twice. */
data class WorkTicketRequest(val ticketId: String, val spaceId: String? = null, val nonce: Long = workStamp())

/** A project asked from outside (a deep link `brain://work/…/projects/<id>`); `nonce` = twice counts twice. */
data class WorkProjectRequest(val projectId: String, val spaceId: String? = null, val nonce: Long = workStamp(), val tab: ProjectTab = ProjectTab.PANORAMICA)

/** A personal section asked from outside while the lens is on (SectionNav); `nonce` = twice counts twice. */
data class WorkSectionRequest(val section: AppSection, val nonce: Long = workStamp())

private val WorkSaver = listSaver<WorkState, String>(save = { WorkNav.save(it) }, restore = { WorkNav.restore(it) })

/** Height of the glass nav bar (as the personal shell). */
private val NAV_BAR_HEIGHT = 78.dp

/**
 * The Lavoro shell (SPEC §77, §131): what Second Brain shows with «Modalità
 * Lavoro» on. Bar: Oggi · Progetti · [ERI orb] · Ticket · Altro. Oggi, Progetti
 * and Ticket read EVERY work space of the person ([WorkMerge]); a project or a
 * ticket opens in its own space; ERI and Altro are one space's, picked with
 * chips only with two or more (§95.10). The switch in the top bar turns the
 * lens off (the personal shell, its navigation state kept by HomeScreen);
 * Altro also opens the personal sections here.
 *
 * [orb] draws the bar's orb (HomeScreen's, so ERI looks the same in both shells).
 */
@Composable
fun WorkShell(
    app: BrainServices,
    spaces: List<Space>,
    profile: Profile?,
    onProfileClick: () -> Unit,
    ticketRequest: WorkTicketRequest? = null,
    projectRequest: WorkProjectRequest? = null,
    sectionRequest: WorkSectionRequest? = null,
    /** A personal section of «Altro» drawn inside this shell (the platform's own screens, SPEC 605's table). */
    sectionContent: @Composable (section: AppSection, modifier: Modifier) -> Unit = { _, _ -> },
    screens: WorkScreens = WorkScreens(),
    /** DEBUG SEAM (iOS `-eriDevWorkTab`): the tab shown first. */
    initialTab: WorkTab = WorkTab.OGGI,
    /** The view model of a work space: Android's keeps it across a rotation (`viewModel(key)`), the default lives as long as the shell. */
    viewModelFor: @Composable (spaceId: String) -> WorkViewModel = { id -> remember(app, id) { WorkViewModel(app, id) } },
    orb: @Composable (onTap: () -> Unit) -> Unit,
) {
    if (spaces.isEmpty()) return
    val errors = rememberWorkErrorTexts()
    val vms = spaces.map { s -> key(s.id) { viewModelFor(s.id) } }
    val uis = vms.map { v -> key(v.spaceId) { v.describe = errors::of; v.state.collectAsStateWithLifecycle().value } }
    val merged = WorkMerge.merge(vms.map { it.spaceId }.zip(uis))
    var nav by rememberSaveable(stateSaver = WorkSaver) { mutableStateOf(WorkState(tab = initialTab)) }
    /** ERI and Altro with two or more work spaces: the one shown (null = the first). */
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
    LaunchedEffect(sectionRequest) { sectionRequest?.let { nav = WorkNav.openSection(nav, it.section.name) } }
    LaunchedEffect(spaces.map { it.id }) { vms.forEach { it.refreshToday() } }
    if (WorkNav.back(nav) != null) PlatformBackHandler { WorkNav.back(nav)?.let { nav = it } }
    vms.forEachIndexed { i, v -> key(v.spaceId) { SnackMessage(uis[i].message, v::consumeMessage) } }

    val openTicket: (String) -> Unit = { ref -> nav = WorkNav.openTicket(nav, ref, spaceFor(ref)) }
    val openProject: (String) -> Unit = { pid -> nav = WorkNav.openProject(nav, pid, space = spaceFor(pid)) }
    val listName = if (many) stringResource(Res.string.work_lens_short) else primary.name
    val section = nav.section?.let { n -> AppSection.entries.firstOrNull { it.name == n } }

    val navInset = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        Column(Modifier.fillMaxSize().statusBarsPadding().padding(bottom = NAV_BAR_HEIGHT + navInset)) {
            val project = nav.project?.let { pid -> ui.projects.data?.firstOrNull { it.id == pid } }
            val (kicker, title) = when {
                section != null -> listName to stringResource(section.label)
                nav.project != null -> stringResource(Res.string.work_project_kicker) to (project?.name ?: ui.hubs[nav.project]?.data?.project?.name ?: "…")
                nav.tab == WorkTab.OGGI -> todayKicker(listName) to stringResource(Res.string.work_tab_today)
                nav.tab == WorkTab.PROGETTI -> listName to stringResource(Res.string.work_tab_projects)
                nav.tab == WorkTab.ERI -> focus.name to "ERI"
                nav.tab == WorkTab.TICKET -> listName to stringResource(Res.string.work_tab_tickets)
                else -> focus.name to stringResource(Res.string.work_tab_more)
            }
            val back: (() -> Unit)? = when {
                section != null -> ({ nav = nav.copy(section = null) })
                nav.project != null -> ({ nav = WorkNav.back(nav.copy(ticket = null)) ?: nav })
                else -> null
            }
            WorkTopBar(app, kicker, title, profile, onProfileClick, onBack = back)
            AnimatedContent(
                targetState = ProjectSections.contentKey(nav),
                transitionSpec = { fadeIn() togetherWith fadeOut() },
                label = "work",
                modifier = Modifier.weight(1f).fillMaxWidth(),
            ) { st ->
                val pid = st.project
                val tab = st.tab
                val sec = st.section?.let { n -> AppSection.entries.firstOrNull { it.name == n } }
                when {
                    sec != null -> sectionContent(sec, Modifier.fillMaxSize())
                    pid != null -> ProjectPage(vm, ui, focus, pid, nav.projectTab, onTab = { nav = WorkNav.projectTab(nav, it) }, onTicket = { nav = WorkNav.openTicket(nav, it) })
                    tab == WorkTab.OGGI -> WorkToday(primaryVm, merged, primary, onTicket = openTicket,
                        onEri = { nav = WorkNav.go(nav, WorkTab.ERI) }, onProject = openProject,
                        vmFor = { id -> vmOf(spaceFor(id)) }, allSpaces = many)
                    tab == WorkTab.PROGETTI -> WorkProjects(primaryVm, merged, primary, onOpen = openProject,
                        spaceLabel = { id -> if (many) spaces.firstOrNull { it.id == merged.spaceOf[id] }?.name else null })
                    tab == WorkTab.ERI -> Column(Modifier.fillMaxSize()) {
                        if (many) WorkSpaceChips(spaces, focus.id) { picked = it }
                        Box(Modifier.weight(1f)) { WorkEri(vm, ui, focus) }
                    }
                    tab == WorkTab.TICKET -> WorkTickets(primaryVm, merged, primary, onTicket = openTicket,
                        vmFor = { projectId -> vmOf(spaceFor(projectId)) }, refreshAll = { vms.forEach { it.refreshAllOpen() } })
                    else -> Column(Modifier.fillMaxSize()) {
                        if (many) WorkSpaceChips(spaces, focus.id) { picked = it }
                        Box(Modifier.weight(1f)) {
                            WorkMore(vm, ui, focus, screens,
                                onSection = { nav = WorkNav.openSection(nav, it.name) },
                                onPersonal = { profile?.id?.let { id -> app.workLens.set(id, false) } })
                        }
                    }
                }
            }
        }
        BrainNavBar(
            left = listOf(
                NavSlot(stringResource(Res.string.work_tab_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny),
                NavSlot(stringResource(Res.string.work_tab_projects), Icons.Outlined.FolderOpen, Icons.Rounded.FolderOpen),
            ),
            right = listOf(
                NavSlot(stringResource(Res.string.work_tab_tickets), Icons.Outlined.ConfirmationNumber, Icons.Rounded.ConfirmationNumber, badge = merged.mine.data?.size ?: 0),
                NavSlot(stringResource(Res.string.work_tab_more), Icons.Outlined.GridView, Icons.Rounded.GridView, badge = merged.held.size),
            ),
            selected = when (nav.tab) {
                WorkTab.OGGI -> 0; WorkTab.PROGETTI -> 1; WorkTab.TICKET -> 2; WorkTab.ALTRO -> 3; WorkTab.ERI -> null
            },
            onSelect = { i -> nav = WorkNav.go(nav, listOf(WorkTab.OGGI, WorkTab.PROGETTI, WorkTab.TICKET, WorkTab.ALTRO)[i]) },
            centerLabel = "ERI",
            centerSelected = nav.tab == WorkTab.ERI,
            bottomInset = navInset,
            modifier = Modifier.align(Alignment.BottomCenter),
        ) { orb { nav = WorkNav.go(nav, WorkTab.ERI) } }
    }
    nav.ticket?.let { ref ->
        TicketSheet(vm, ui, focus, ref, onDismiss = { nav = nav.copy(ticket = null); vm.closeTicket() })
    }
}

/** The work space ERI and Altro show, with two or more (SPEC §95.10: names only then). */
@Composable
private fun WorkSpaceChips(spaces: List<Space>, selected: String, onPick: (String) -> Unit) {
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        spaces.forEach { s -> BrainChip(s.name, selected = s.id == selected, onClick = { onPick(s.id) }, modifier = Modifier.height(44.dp).padding(vertical = 6.dp)) }
    }
}

/** Kicker (mono, uppercase) + title, the space chip and the avatar; a back arrow on a project page. */
@Composable
private fun WorkTopBar(app: BrainServices, kicker: String, title: String, profile: Profile?, onProfileClick: () -> Unit, onBack: (() -> Unit)?) {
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
        WorkLensToggle(app)
        val cd = stringResource(Res.string.work_profile_cd)
        Box(
            Modifier.size(44.dp).clip(CircleShape).clickable(onClick = onProfileClick).semantics { contentDescription = cd },
            contentAlignment = Alignment.Center,
        ) {
            Box(Modifier.size(34.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape), contentAlignment = Alignment.Center) {
                Text(profile?.initials?.take(2) ?: "?", style = BrainType.label, color = c.t1)
            }
        }
    }
}
