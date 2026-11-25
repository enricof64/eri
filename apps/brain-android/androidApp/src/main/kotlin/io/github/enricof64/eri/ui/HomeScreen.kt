package io.github.enricof64.eri.ui

import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import android.view.HapticFeedbackConstants
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material.icons.outlined.GridView
import androidx.compose.material.icons.outlined.Notifications
import androidx.compose.material.icons.outlined.Psychology
import androidx.compose.material.icons.outlined.WbSunny
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.VerticalDivider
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.PointerEventTimeoutCancellationException
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.onLongClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.orb
import io.github.enricof64.eri.inbox.Inbox
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.assist.AssistScreen
import io.github.enricof64.eri.ui.components.BrainBadge
import io.github.enricof64.eri.ui.components.BrainNavBar
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.VoiceVisuals
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.sections.AppSection
import io.github.enricof64.eri.ui.sections.MoreScreen
import io.github.enricof64.eri.ui.sections.SectionContent
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.ui.notifications.PushOffBanner
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TimeOfDay
import io.github.enricof64.eri.ui.today.TodayScreen
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.*

/** `nonce` distingue due richieste uguali di fila (due notifiche che aprono ERI). */
data class TabRequest(val tab: Int, val nonce: Long)

private val ShellSaver = listSaver<ShellState, String>(save = { ShellNav.save(it) }, restore = { ShellNav.restore(it) })

/** Height of the glass nav bar (without the system navigation inset). */
private val NAV_BAR_HEIGHT = 78.dp

/**
 * The shell of Second Brain (redesign v1).
 * - Phone (< 600 dp): content + glass nav bar of 5 slots, Oggi · Agenda ·
 *   [ERI orb] · Memorie · Altro. Tap on the orb → ERI; long-press (450 ms) →
 *   ERI listening. Every other section lives under «Altro»; a sub-section has
 *   a back arrow and Back returns where it was opened from ([ShellNav]).
 * - Medium/large (≥ 600 dp, foldable open): the same 5 destinations in a rail;
 *   ≥ 900 dp on Oggi, Oggi and ERI stay side by side.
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
    /** A work ticket asked from outside (SPEC §77): opened by the Lavoro shell. */
    workTicket: io.github.enricof64.eri.ui.work.WorkTicketRequest? = null,
    /** A work project asked from outside (SPEC §77): opened by the Lavoro shell. */
    workProject: io.github.enricof64.eri.ui.work.WorkProjectRequest? = null,
) {
    // SPEC §131: «Modalità Lavoro» on (and a work space) draws the Lavoro shell over every
    // work space; the personal state below is kept as it is
    val spaces = io.github.enricof64.eri.ui.spaces.rememberSpaces()
    val lens = io.github.enricof64.eri.ui.spaces.rememberWorkLens(spaces)
    val work = io.github.enricof64.eri.ui.work.ShellKind.of(spaces, lens) == io.github.enricof64.eri.ui.work.ShellKind.WORK
    var workSection by remember { mutableStateOf<io.github.enricof64.eri.ui.work.WorkSectionRequest?>(null) }
    var nav by rememberSaveable(stateSaver = ShellSaver) { mutableStateOf(ShellState(tab = initialTab)) }
    LaunchedEffect(tabRequest) {
        tabRequest?.let { nav = ShellNav.fromTabRequest(nav, it.tab) }
    }
    // Push notifications: banner (2026-10-25)
    val context = LocalContext.current
    val pushState by PushManager.state.collectAsStateWithLifecycle()
    androidx.lifecycle.compose.LifecycleStartEffect(Unit) { PushManager.refresh(context.applicationContext); onStopOrDispose { } }
    // P7: una sezione chiesta da fuori (deep link brain://calls, «Apri contatto», notifiche)
    val sectionReq by io.github.enricof64.eri.ui.sections.SectionNav.section.collectAsState()
    LaunchedEffect(sectionReq) {
        sectionReq?.let {
            nav = ShellNav.open(nav, it.section)
            // with the lens on the section opens inside the Lavoro shell (no section disappears)
            if (work) workSection = io.github.enricof64.eri.ui.work.WorkSectionRequest(it.section)
            io.github.enricof64.eri.ui.sections.SectionNav.consumeSection()
        }
    }
    BackHandler(enabled = !work && ShellNav.back(nav) != null) { ShellNav.back(nav)?.let { nav = it } }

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
    val openSection: (AppSection) -> Unit = { nav = ShellNav.open(nav, it) }
    val talk: () -> Unit = { nav = ShellNav.go(nav, ShellTab.ERI); assistVm.requestListen() }

    if (work) {
        io.github.enricof64.eri.ui.work.WorkShell(io.github.enricof64.eri.shared.spaces.SpaceRules.workSpaces(spaces), profile, onProfileClick,
            workTicket, workProject, workSection) { onTap ->
            NavOrb(visuals, tod, size = 84, onTap = onTap, onLongPress = onTap)
        }
        return
    }

    BoxWithConstraints(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val width = maxWidth
        if (width >= 600.dp) {
            Row(Modifier.fillMaxSize()) {
                ShellRail(nav, visuals, tod, profile, onProfileClick, onTab = { nav = ShellNav.go(nav, it) }, onTalk = talk, onBell = { openSection(AppSection.NOTIFICHE) })
                val content = Modifier.weight(1f).fillMaxHeight()
                if (width >= 900.dp && nav.tab == ShellTab.OGGI && nav.sub == null) {
                    Column(content.statusBarsPadding()) {
                        TopBar(profile, visuals, tod, onProfileClick, onInbox = { openSection(AppSection.NOTIFICHE) })
                        Row(Modifier.fillMaxSize()) {
                            TodayScreen(todayVm, profile?.displayName ?: profile?.name, Modifier.weight(1.15f).fillMaxHeight())
                            VerticalDivider(color = BrainTheme.colors.line)
                            Surface(color = MaterialTheme.colorScheme.surfaceContainerLowest, modifier = Modifier.weight(1f).fillMaxHeight()) {
                                AssistScreen(assistVm, Modifier.navigationBarsPadding().padding(bottom = Space.sm))
                            }
                        }
                    }
                } else {
                    Box(content.statusBarsPadding().navigationBarsPadding()) {
                        ShellContent(nav, profile, todayVm, assistVm, visuals, tod, onProfileClick, openSection) { ShellNav.back(nav)?.let { nav = it } }
                    }
                }
            }
        } else {
            val navInset = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
            Box(Modifier.fillMaxSize()) {
                Column(Modifier.fillMaxSize().statusBarsPadding().padding(bottom = NAV_BAR_HEIGHT + navInset)) {
                    if (!pushState.enabled && profile != null) {
                        PushOffBanner(onEnable = { PushManager.refresh(context.applicationContext) }, modifier = Modifier.fillMaxWidth())
                    }
                    Box(Modifier.fillMaxSize()) {
                        ShellContent(nav, profile, todayVm, assistVm, visuals, tod, onProfileClick, openSection) { ShellNav.back(nav)?.let { nav = it } }
                    }
                }
                val unread by Inbox.unread.collectAsState()
                BrainNavBar(
                    left = listOf(
                        NavSlot(stringResource(R.string.nav_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny),
                        NavSlot(stringResource(Res.string.nav_agenda), Icons.Outlined.CalendarMonth, Icons.Rounded.CalendarMonth),
                    ),
                    right = listOf(
                        NavSlot(stringResource(Res.string.nav_memories), Icons.Outlined.Psychology, Icons.Rounded.Psychology),
                        // «Notifiche» sta sotto «Altro»: il badge delle non lette va qui.
                        NavSlot(stringResource(Res.string.nav_more), Icons.Outlined.GridView, Icons.Rounded.GridView, badge = unread),
                    ),
                    selected = when (nav.tab) {
                        ShellTab.OGGI -> 0; ShellTab.AGENDA -> 1; ShellTab.MEMORIE -> 2; ShellTab.ALTRO -> 3; ShellTab.ERI -> null
                    },
                    onSelect = { i -> nav = ShellNav.go(nav, listOf(ShellTab.OGGI, ShellTab.AGENDA, ShellTab.MEMORIE, ShellTab.ALTRO)[i]) },
                    centerLabel = stringResource(Res.string.nav_eri),
                    centerSelected = nav.tab == ShellTab.ERI,
                    bottomInset = navInset,
                    modifier = Modifier.align(Alignment.BottomCenter),
                ) {
                    NavOrb(visuals, tod, size = 84, onTap = { nav = ShellNav.go(nav, ShellTab.ERI) }, onLongPress = talk)
                }
            }
        }
    }
}

/**
 * The orb of the nav bar: tap → ERI, hold 450 ms → ERI listening (with a
 * haptic tick). A finger on it swells the core (press), no pull/ripples: it is
 * a button, not the interactive hero.
 */
@Composable
internal fun NavOrb(visuals: VoiceVisuals, tod: TimeOfDay, size: Int, onTap: () -> Unit, onLongPress: () -> Unit) {
    val view = LocalView.current
    val eriLabel = stringResource(Res.string.nav_eri)
    val openEri = stringResource(Res.string.nav_open_eri)
    val talkEri = stringResource(Res.string.nav_talk_eri)
    val tap by rememberUpdatedState(onTap)
    val long by rememberUpdatedState(onLongPress)
    VoiceOrb(
        visuals,
        size = size.dp,
        style = OrbStyle.Nav.copy(bias = tod.bias),
        modifier = Modifier
            .clip(CircleShape)
            .semantics {
                role = Role.Button
                contentDescription = eriLabel
                onClick(openEri) { tap(); true }
                onLongClick(talkEri) { long(); true }
            }
            .pointerInput(visuals) {
                awaitEachGesture {
                    awaitFirstDown()
                    visuals.pressDown(withRipple = false)
                    try {
                        var held = false
                        val up = try {
                            withTimeout(ShellNav.LONG_PRESS_MS) { waitForUpOrCancellation() }
                        } catch (_: PointerEventTimeoutCancellationException) {
                            held = true
                            null
                        }
                        if (held) {
                            // still held after 450 ms: talk
                            view.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
                            long()
                            waitForUpOrCancellation()?.consume()
                        } else if (up != null) {
                            up.consume()
                            tap()
                        }
                    } finally {
                        visuals.release()
                    }
                }
            },
    )
}

/** The current destination: a tab, the «Altro» grid or a sub-section with its back arrow. */
@Composable
private fun ShellContent(
    nav: ShellState,
    profile: Profile?,
    todayVm: TodayViewModel,
    assistVm: AssistViewModel,
    visuals: VoiceVisuals,
    tod: TimeOfDay,
    onProfileClick: () -> Unit,
    openSection: (AppSection) -> Unit,
    onBack: () -> Unit,
) {
    AnimatedContent(
        targetState = nav,
        contentKey = { it.tab to it.sub },
        transitionSpec = {
            val dir = if (targetState.tab.ordinal >= initialState.tab.ordinal) 1 else -1
            (fadeIn() + slideInHorizontally { dir * it / 10 }) togetherWith fadeOut()
        },
        label = "shell",
    ) { st ->
        val sub = st.sub
        when {
            sub != null -> Column(Modifier.fillMaxSize()) {
                Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onBack) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(R.string.nav_back), tint = BrainTheme.colors.t1)
                    }
                }
                SectionContent(sub, Modifier.weight(1f).fillMaxWidth())
            }
            // the top bar scrolls with Oggi, over its time-of-day halo
            st.tab == ShellTab.OGGI -> TodayScreen(todayVm, profile?.displayName ?: profile?.name, Modifier.fillMaxSize()) {
                TopBar(profile, visuals, tod, onProfileClick, onInbox = { openSection(AppSection.NOTIFICHE) })
            }
            st.tab == ShellTab.ERI -> AssistScreen(assistVm, Modifier.fillMaxSize())
            st.tab == ShellTab.AGENDA -> SectionContent(AppSection.CALENDARIO, Modifier.fillMaxSize())
            st.tab == ShellTab.MEMORIE -> SectionContent(AppSection.MEMORIE, Modifier.fillMaxSize())
            else -> MoreScreen(openSection, onSettings = onProfileClick)
        }
    }
}

/**
 * Oggi's top bar: 28 dp orb (no halo, time-of-day bias), «Second Brain»,
 * the bell with the unread badge, the avatar (profiles and settings).
 */
@Composable
private fun TopBar(profile: Profile?, visuals: VoiceVisuals, tod: TimeOfDay, onProfileClick: () -> Unit, onInbox: () -> Unit) {
    val c = BrainTheme.colors
    val notifLabel = stringResource(TodayRes.string.nav_notifications)
    val profileLabel = stringResource(Res.string.nav_profile_settings)
    Row(
        Modifier.fillMaxWidth().padding(start = 20.dp, end = 14.dp, top = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        VoiceOrb(visuals, size = 28.dp, style = OrbStyle.TopBar.copy(bias = tod.bias))
        Text(stringResource(R.string.app_name), style = BrainType.cardTitle.copy(fontSize = BrainType.body.fontSize, letterSpacing = BrainType.cardTitle.letterSpacing), color = c.t1,
            maxLines = 1, modifier = Modifier.weight(1f))
        // SPEC §131: «Modalità Lavoro», where the space switcher was; nothing without a work space
        io.github.enricof64.eri.ui.spaces.WorkLensToggle()
        // Campanella: le notifiche ricevute (archivio), con le non lette.
        val unread by Inbox.unread.collectAsState()
        Box(Modifier.size(40.dp).clip(CircleShape).clickable(onClick = onInbox).semantics { contentDescription = notifLabel }, contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Notifications, null, tint = c.t1, modifier = Modifier.size(22.dp))
            BrainBadge(unread, Modifier.align(Alignment.TopEnd).offset(x = (-3).dp, y = 6.dp), height = 16.dp)
        }
        Box(
            Modifier.size(34.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape)
                .clickable(onClick = onProfileClick).semantics { contentDescription = profileLabel },
            contentAlignment = Alignment.Center,
        ) { Text(profile?.initials?.take(2) ?: "?", style = BrainType.label.copy(fontSize = BrainType.label.fontSize * 1.04f), color = c.t1) }
    }
}

/** Rail for the inner screen: the same 5 destinations (orb in the middle), then the bell and the avatar. */
@Composable
private fun ShellRail(
    nav: ShellState,
    visuals: VoiceVisuals,
    tod: TimeOfDay,
    profile: Profile?,
    onProfileClick: () -> Unit,
    onTab: (ShellTab) -> Unit,
    onTalk: () -> Unit,
    onBell: () -> Unit,
) {
    val c = BrainTheme.colors
    val profileLabel = stringResource(Res.string.nav_profile_settings)
    val colors = NavigationRailItemDefaults.colors(
        selectedIconColor = c.t1, selectedTextColor = c.t1, indicatorColor = c.s2,
        unselectedIconColor = c.t3, unselectedTextColor = c.t3,
    )
    NavigationRail(containerColor = c.bg) {
        Column(
            Modifier.fillMaxHeight().verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(Space.xs),
        ) {
            Spacer(Modifier.statusBarsPadding().height(Space.md))
            @Composable
            fun item(tab: ShellTab, label: String, icon: ImageVector, filled: ImageVector, badge: Int = 0) {
                val sel = nav.tab == tab
                NavigationRailItem(
                    selected = sel, onClick = { onTab(tab) }, colors = colors,
                    icon = {
                        Box {
                            Icon(if (sel) filled else icon, null)
                            BrainBadge(badge, Modifier.align(Alignment.TopEnd).offset(x = 10.dp, y = (-6).dp), height = 16.dp)
                        }
                    },
                    label = { Text(label, style = BrainType.navLabel) },
                )
            }
            item(ShellTab.OGGI, stringResource(R.string.nav_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny)
            item(ShellTab.AGENDA, stringResource(Res.string.nav_agenda), Icons.Outlined.CalendarMonth, Icons.Rounded.CalendarMonth)
            Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(vertical = Space.sm)) {
                NavOrb(visuals, tod, size = 64, onTap = { onTab(ShellTab.ERI) }, onLongPress = onTalk)
                Text(stringResource(Res.string.nav_eri), style = BrainType.navLabel, color = if (nav.tab == ShellTab.ERI) c.t1 else c.t3)
            }
            item(ShellTab.MEMORIE, stringResource(Res.string.nav_memories), Icons.Outlined.Psychology, Icons.Rounded.Psychology)
            val unread by Inbox.unread.collectAsState()
            item(ShellTab.ALTRO, if (nav.sub != null) stringResource(nav.sub.label) else stringResource(Res.string.nav_more), Icons.Outlined.GridView, Icons.Rounded.GridView, badge = unread)
            Spacer(Modifier.height(Space.xl))
            NavigationRailItem(
                selected = nav.sub == AppSection.NOTIFICHE, onClick = onBell, colors = colors,
                icon = { Icon(if (nav.sub == AppSection.NOTIFICHE) Icons.Rounded.Notifications else Icons.Outlined.Notifications, null) },
                label = { Text(stringResource(TodayRes.string.nav_notifications), style = BrainType.navLabel) },
            )
            Box(
                Modifier.padding(vertical = Space.lg).size(40.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape)
                    .clickable(onClick = onProfileClick).semantics { contentDescription = profileLabel },
                contentAlignment = Alignment.Center,
            ) { Text(profile?.initials?.take(2) ?: "?", style = BrainType.label, color = c.t1) }
            Spacer(Modifier.navigationBarsPadding())
        }
    }
}
