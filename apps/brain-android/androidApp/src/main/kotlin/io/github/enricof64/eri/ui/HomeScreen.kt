// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.listSaver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.orb
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.nav.ShellFrame
import io.github.enricof64.eri.brainshell.nav.ShellNav
import io.github.enricof64.eri.brainshell.nav.ShellOrb
import io.github.enricof64.eri.brainshell.nav.ShellSlots
import io.github.enricof64.eri.brainshell.nav.ShellState
import io.github.enricof64.eri.brainshell.nav.ShellTab
import io.github.enricof64.eri.inbox.Inbox
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.assist.AssistScreen
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.notifications.PushOffBanner
import io.github.enricof64.eri.ui.sections.MoreScreen
import io.github.enricof64.eri.ui.sections.SectionContent
import io.github.enricof64.eri.ui.theme.TimeOfDay
import io.github.enricof64.eri.ui.today.TodayScreen
import io.github.enricof64.eri.brainshell.work.WorkProjectRequest
import io.github.enricof64.eri.brainshell.work.WorkTicketRequest
import io.github.enricof64.eri.ui.work.ProjectsRequests

/** `nonce` distingue due richieste uguali di fila (due notifiche che aprono ERI). */
data class TabRequest(val tab: Int, val nonce: Long)

private val ShellSaver = listSaver<ShellState, String>(save = { ShellNav.save(it) }, restore = { ShellNav.restore(it) })

/**
 * The shell of Second Brain (redesign v1) on Android. The frame (bar, rail, top bar, back row, transitions, the wide split) is
 * `:core:brainshell`'s [ShellFrame] (SPEC 562); this is what is Android's: the deep-link requests, the push banner,
 * the Assist in the ERI tab and what each destination shows.
 */
@Composable
fun HomeScreen(
    profile: Profile?,
    todayVm: TodayViewModel,
    assistVm: AssistViewModel,
    onProfileClick: () -> Unit,
    /** Richiesta di cambio scheda da un deep link (0 = Oggi, 1 = ERI). */
    tabRequest: TabRequest? = null,
    /** The first tab shown (debug design gallery). */
    initialTab: ShellTab = ShellTab.OGGI,
    /** A work ticket asked from outside (SPEC §77): opened by Progetti. */
    workTicket: WorkTicketRequest? = null,
    /** A work project asked from outside (SPEC §77): opened by Progetti. */
    workProject: WorkProjectRequest? = null,
) {
    var nav by rememberSaveable(stateSaver = ShellSaver) { mutableStateOf(ShellState(tab = initialTab)) }
    LaunchedEffect(tabRequest) {
        tabRequest?.let { nav = ShellNav.fromTabRequest(nav, it.tab) }
    }
    // Push notifications: banner (2026-10-25)
    val context = LocalContext.current
    val pushState by PushManager.state.collectAsStateWithLifecycle()
    androidx.lifecycle.compose.LifecycleStartEffect(Unit) { PushManager.refresh(context.applicationContext); onStopOrDispose { } }
    // P7: una sezione chiesta da fuori (deep link brain://calls, «Apri contatto», notifiche)
    val sectionReq by SectionNav.section.collectAsState()
    LaunchedEffect(sectionReq) {
        sectionReq?.let {
            nav = ShellNav.open(nav, it.section)
            SectionNav.consumeSection()
        }
    }

    // SPEC 834: a ticket or a project asked from outside opens the Progetti section (which acts on it once)
    LaunchedEffect(workTicket, workProject) {
        if (workTicket == null && workProject == null) return@LaunchedEffect
        ProjectsRequests.ticket.value = workTicket
        ProjectsRequests.project.value = workProject
        nav = ShellNav.open(nav, AppSection.PROGETTI)
    }

    val assist by assistVm.state.collectAsStateWithLifecycle()
    val voice = assist.voice
    val orbMode = when {
        voice != null -> voice.phase.orb()
        assist.sending -> OrbMode.THINKING
        else -> OrbMode.IDLE
    }
    val input by rememberUpdatedState(voice?.inputLevel ?: 0f)
    val visuals = rememberVoiceVisuals(orbMode, inputLevel = { input }, outputLevel = assistVm::voiceOutputLevel, haptics = false)
    val tod = remember { TimeOfDay.now() }
    val talk: () -> Unit = { nav = ShellNav.go(nav, ShellTab.ERI); assistVm.requestListen() }

    val name = profile?.displayName ?: profile?.name
    val unread by Inbox.unread.collectAsState()
    ShellFrame(
        nav = nav,
        onNav = { nav = it },
        initials = profile?.initials?.take(2) ?: "?",
        unread = unread,
        visuals = visuals,
        tod = tod,
        onProfileClick = onProfileClick,
        onTalk = talk,
        banner = if (!pushState.enabled && profile != null) {
            { PushOffBanner(onEnable = { PushManager.refresh(context.applicationContext) }, modifier = Modifier.fillMaxWidth()) }
        } else null,
        slots = ShellSlots(
            today = { modifier, topBar -> if (topBar != null) TodayScreen(todayVm, name, modifier, topBar = topBar) else TodayScreen(todayVm, name, modifier) },
            eri = { modifier -> AssistScreen(assistVm, modifier) },
            section = { section, modifier -> SectionContent(section, modifier) },
            more = { open -> MoreScreen(open, onSettings = onProfileClick) },
        ),
    )
}
