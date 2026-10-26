package io.github.enricof64.eri.ui.work

import androidx.activity.compose.BackHandler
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.ui.components.BrainNavBar
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.sections.SnackMessage
import io.github.enricof64.eri.ui.spaces.SecondBrainSpaceSwitcher
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** A ticket asked from outside (a notification's `brain://work/…/tickets/<id>`); `nonce` = twice counts twice. */
data class WorkTicketRequest(val ticketId: String, val nonce: Long = System.nanoTime())

/** A project asked from outside (a deep link `brain://work/…/projects/<id>`); `nonce` = twice counts twice. */
data class WorkProjectRequest(val projectId: String, val nonce: Long = System.nanoTime())

private val WorkSaver = listSaver<WorkState, String>(save = { WorkNav.save(it) }, restore = { WorkNav.restore(it) })

/** Height of the glass nav bar (as the personal shell). */
private val NAV_BAR_HEIGHT = 78.dp

/**
 * The Lavoro shell (SPEC §77): what Second Brain shows while a work space is
 * active. Bar: Oggi · Progetti · [ERI orb] · Ticket · Altro. The space chip at
 * the top switches spaces; Personale brings back the personal shell exactly
 * as it was (its navigation state is kept by HomeScreen, untouched).
 *
 * [orb] draws the bar's orb (HomeScreen's, so ERI looks the same in both shells).
 */
@Composable
fun WorkShell(
    space: Space,
    profile: Profile?,
    onProfileClick: () -> Unit,
    ticketRequest: WorkTicketRequest? = null,
    projectRequest: WorkProjectRequest? = null,
    orb: @Composable (onTap: () -> Unit) -> Unit,
) {
    val app = LocalContext.current.container
    val ctx = LocalContext.current
    val vm = viewModel(key = "work-${space.id}") { WorkViewModel(app, space.id) }
    vm.describe = { describeWorkError(ctx, it) }
    val ui by vm.state.collectAsStateWithLifecycle()
    var nav by rememberSaveable(space.id, stateSaver = WorkSaver) { mutableStateOf(WorkState()) }
    LaunchedEffect(ticketRequest) { ticketRequest?.let { nav = WorkNav.openTicket(nav, it.ticketId) } }
    LaunchedEffect(projectRequest) { projectRequest?.let { nav = WorkNav.openProject(nav, it.projectId) } }
    LaunchedEffect(space.id) { vm.refreshToday() }
    BackHandler(enabled = WorkNav.back(nav) != null) { WorkNav.back(nav)?.let { nav = it } }
    SnackMessage(ui.message, vm::consumeMessage)

    val navInset = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        Column(Modifier.fillMaxSize().statusBarsPadding().padding(bottom = NAV_BAR_HEIGHT + navInset)) {
            val project = nav.project?.let { pid -> ui.projects.data?.firstOrNull { it.id == pid } }
            val (kicker, title) = when {
                nav.project != null -> stringResource(R.string.work_project_kicker) to (project?.name ?: ui.hubs[nav.project]?.data?.project?.name ?: "…")
                nav.tab == WorkTab.OGGI -> todayKicker(space) to stringResource(R.string.work_tab_today)
                nav.tab == WorkTab.PROGETTI -> space.name to stringResource(R.string.work_tab_projects)
                nav.tab == WorkTab.ERI -> space.name to "ERI"
                nav.tab == WorkTab.TICKET -> space.name to stringResource(R.string.work_tab_tickets)
                else -> space.name to stringResource(R.string.work_tab_more)
            }
            WorkTopBar(kicker, title, profile, onProfileClick, onBack = if (nav.project != null) ({ nav = WorkState(tab = WorkTab.PROGETTI) }) else null)
            AnimatedContent(
                targetState = Triple(nav.tab, nav.project, nav.projectTab),
                transitionSpec = { fadeIn() togetherWith fadeOut() },
                label = "work",
                modifier = Modifier.weight(1f).fillMaxWidth(),
            ) { (tab, pid, ptab) ->
                when {
                    pid != null -> ProjectPage(vm, ui, space, pid, ptab, onTab = { nav = WorkNav.projectTab(nav, it) }, onTicket = { nav = WorkNav.openTicket(nav, it) })
                    tab == WorkTab.OGGI -> WorkToday(vm, ui, space, onTicket = { nav = WorkNav.openTicket(nav, it) },
                        onEri = { nav = WorkNav.go(nav, WorkTab.ERI) }, onProject = { nav = WorkNav.openProject(nav, it) })
                    tab == WorkTab.PROGETTI -> WorkProjects(vm, ui, space, onOpen = { nav = WorkNav.openProject(nav, it) })
                    tab == WorkTab.ERI -> WorkEri(vm, ui, space)
                    tab == WorkTab.TICKET -> WorkTickets(vm, ui, space, onTicket = { nav = WorkNav.openTicket(nav, it) })
                    else -> WorkMore(vm, ui, space)
                }
            }
        }
        BrainNavBar(
            left = listOf(
                NavSlot(stringResource(R.string.work_tab_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny),
                NavSlot(stringResource(R.string.work_tab_projects), Icons.Outlined.FolderOpen, Icons.Rounded.FolderOpen),
            ),
            right = listOf(
                NavSlot(stringResource(R.string.work_tab_tickets), Icons.Outlined.ConfirmationNumber, Icons.Rounded.ConfirmationNumber, badge = ui.mine.data?.size ?: 0),
                NavSlot(stringResource(R.string.work_tab_more), Icons.Outlined.GridView, Icons.Rounded.GridView, badge = ui.held.size),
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
        TicketSheet(vm, ui, space, ref, onDismiss = { nav = nav.copy(ticket = null); vm.closeTicket() })
    }
}

/** Kicker (mono, uppercase) + title, the space chip and the avatar; a back arrow on a project page. */
@Composable
private fun WorkTopBar(kicker: String, title: String, profile: Profile?, onProfileClick: () -> Unit, onBack: (() -> Unit)?) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(start = if (onBack != null) 6.dp else 20.dp, end = 14.dp, top = 10.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (onBack != null) IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(R.string.work_back), tint = c.t1)
        }
        Column(Modifier.weight(1f)) {
            Overline(kicker)
            Text(title, style = BrainType.screenTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        SecondBrainSpaceSwitcher()
        val cd = stringResource(R.string.work_profile_cd)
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
