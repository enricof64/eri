// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.nav

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.chat.ui.PlatformBackHandler
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.nav_notifications
import io.github.enricof64.eri.ui.components.BrainBadge
import io.github.enricof64.eri.ui.components.BrainNavBar
import io.github.enricof64.eri.ui.components.NavOrb
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.VoiceVisuals
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TimeOfDay
import org.jetbrains.compose.resources.stringResource

/** Height of the glass nav bar (without the system navigation inset): the same 78 dp on Android and iOS. */
val SHELL_NAV_BAR_HEIGHT: Dp = 78.dp

/**
 * What the platform puts in the shell's destinations (SPEC 562). The frame draws everything around them: the phone's bar, the
 * rail, the top bar, the back row, the transitions, the two panes of a wide Oggi.
 */
class ShellSlots(
    /** Oggi; [topBar] (null in the wide split) scrolls with it. */
    val today: @Composable (modifier: Modifier, topBar: (@Composable () -> Unit)?) -> Unit,
    /** The ERI tab (Android: the Assist; the chat of iOS joins here later). */
    val eri: @Composable (modifier: Modifier) -> Unit,
    /** A section drawn full size: Agenda, Memorie, or the sub-section of «Altro». */
    val section: @Composable (section: AppSection, modifier: Modifier) -> Unit,
    /** The «Altro» grid; [open] is the tile tap. */
    val more: @Composable (open: (AppSection) -> Unit) -> Unit,
)

/**
 * The shell of ERI Brain (redesign v1), common to the platforms:
 * - Phone (< 600 dp): content + glass nav bar of 5 slots, Oggi · Agenda · [ERI orb] · Memorie · Altro. Tap on the orb → ERI;
 *   long-press (450 ms) → ERI listening ([onTalk]). Every other section lives under «Altro»; a sub-section has a back arrow
 *   and Back returns where it was opened from ([ShellNav]).
 * - Medium/large (≥ 600 dp, foldable open): the same 5 destinations in a rail; ≥ 900 dp on Oggi, Oggi and ERI side by side.
 *
 * [banner] sits above the content on the phone (Android: push notifications are off); [lensToggle] is in Oggi's top bar
 * («Modalità Lavoro», nothing without a work space). [initials] are the profile's (already cut to two letters).
 */
@Composable
fun ShellFrame(
    nav: ShellState,
    onNav: (ShellState) -> Unit,
    initials: String,
    unread: Int,
    visuals: VoiceVisuals,
    tod: TimeOfDay,
    onProfileClick: () -> Unit,
    onTalk: () -> Unit,
    slots: ShellSlots,
    banner: (@Composable () -> Unit)? = null,
    lensToggle: @Composable () -> Unit = {},
    /** Phone: false hides the bar (iOS: while the keyboard is up; the content then keeps the whole height). */
    barVisible: Boolean = true,
    /**
     * iOS' way with the system insets (SPEC 622): the content sits under the safe area (top and sides), the insets the bar covers are
     * consumed (no double padding), and the ERI tab pads itself (the chat knows its own top and keyboard). Android: false.
     */
    platformInsets: Boolean = false,
    /** Replaces what the current destination shows, the bar staying (iOS: Settings, which is no [AppSection]); null = the destination. */
    contentOverride: (@Composable (modifier: Modifier) -> Unit)? = null,
    /** Side padding of Oggi's top bar: iOS' Oggi lines it up with its own cards. */
    topBarStart: Dp = 20.dp,
    topBarEnd: Dp = 14.dp,
) {
    val openSection: (AppSection) -> Unit = { onNav(ShellNav.open(nav, it)) }
    val back: () -> Unit = { ShellNav.back(nav)?.let(onNav) }
    // System Back: sub-section → where it came from; any tab → Oggi; on Oggi the system leaves the app (iOS has no back gesture)
    if (ShellNav.back(nav) != null) PlatformBackHandler(back)
    BoxWithConstraints(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        val width = maxWidth
        if (width >= 600.dp) {
            Row(Modifier.fillMaxSize()) {
                ShellRail(nav, visuals, tod, initials, unread, onProfileClick, onTab = { onNav(ShellNav.go(nav, it)) }, onTalk = onTalk, onBell = { openSection(AppSection.NOTIFICHE) })
                val content = Modifier.weight(1f).fillMaxHeight()
                if (width >= 900.dp && nav.tab == ShellTab.OGGI && nav.sub == null) {
                    Column(content.statusBarsPadding()) {
                        ShellTopBar(initials, unread, visuals, tod, onProfileClick, onInbox = { openSection(AppSection.NOTIFICHE) }, lensToggle = lensToggle)
                        Row(Modifier.fillMaxSize()) {
                            slots.today(Modifier.weight(1.15f).fillMaxHeight(), null)
                            VerticalDivider(color = BrainTheme.colors.line)
                            Surface(color = MaterialTheme.colorScheme.surfaceContainerLowest, modifier = Modifier.weight(1f).fillMaxHeight()) {
                                slots.eri(Modifier.navigationBarsPadding().padding(bottom = Space.sm))
                            }
                        }
                    }
                } else {
                    Box(content.statusBarsPadding().navigationBarsPadding()) {
                        ShellContent(nav, slots, initials, unread, visuals, tod, onProfileClick, openSection, lensToggle, back, contentOverride, topBarStart, topBarEnd)
                    }
                }
            }
        } else {
            val navInset = if (platformInsets) WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom).asPaddingValues().calculateBottomPadding()
                else WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
            val chat = platformInsets && nav.tab == ShellTab.ERI && nav.sub == null && contentOverride == null
            val top = when {
                chat -> Modifier
                platformInsets -> Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                else -> Modifier.statusBarsPadding()
            }
            val bottom = if (barVisible) SHELL_NAV_BAR_HEIGHT + navInset else 0.dp
            // with the bar shown its insets (home indicator) are the bar's: consumed, so the content does not pad them twice; with the keyboard up NOTHING is consumed
            val consume = if (platformInsets && barVisible) Modifier.consumeWindowInsets(WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom)) else Modifier
            Box(Modifier.fillMaxSize()) {
                Column(Modifier.fillMaxSize().then(top).padding(bottom = bottom).then(consume)) {
                    banner?.invoke()
                    Box(Modifier.fillMaxSize()) {
                        ShellContent(nav, slots, initials, unread, visuals, tod, onProfileClick, openSection, lensToggle, back, contentOverride, topBarStart, topBarEnd)
                    }
                }
                if (barVisible) BrainNavBar(
                    left = listOf(
                        NavSlot(stringResource(Res.string.shell_tab_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny),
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
                    onSelect = { i -> onNav(ShellNav.go(nav, listOf(ShellTab.OGGI, ShellTab.AGENDA, ShellTab.MEMORIE, ShellTab.ALTRO)[i])) },
                    centerLabel = stringResource(Res.string.nav_eri),
                    centerSelected = nav.tab == ShellTab.ERI,
                    bottomInset = navInset,
                    modifier = Modifier.align(Alignment.BottomCenter),
                ) {
                    ShellOrb(visuals, tod, size = 84, onTap = { onNav(ShellNav.go(nav, ShellTab.ERI)) }, onLongPress = onTalk)
                }
            }
        }
    }
}

/**
 * The orb of the nav bar: tap → ERI, hold 450 ms → ERI listening (with a haptic tick): the shared [NavOrb] with the labels the
 * screen reader reads. A finger on it swells the core (press), no pull/ripples: it is a button, not the interactive hero.
 */
@Composable
fun ShellOrb(visuals: VoiceVisuals, tod: TimeOfDay, size: Int, onTap: () -> Unit, onLongPress: () -> Unit) {
    NavOrb(
        visuals, onTap = onTap, onLongPress = onLongPress, size = size, bias = tod.bias,
        description = stringResource(Res.string.nav_eri),
        tapLabel = stringResource(Res.string.nav_open_eri),
        longPressLabel = stringResource(Res.string.nav_talk_eri),
    )
}

/** The current destination: a tab, the «Altro» grid or a sub-section with its back arrow. */
@Composable
private fun ShellContent(
    nav: ShellState,
    slots: ShellSlots,
    initials: String,
    unread: Int,
    visuals: VoiceVisuals,
    tod: TimeOfDay,
    onProfileClick: () -> Unit,
    openSection: (AppSection) -> Unit,
    lensToggle: @Composable () -> Unit,
    onBack: () -> Unit,
    override: (@Composable (modifier: Modifier) -> Unit)? = null,
    topBarStart: Dp = 20.dp,
    topBarEnd: Dp = 14.dp,
) {
    if (override != null) {
        override(Modifier.fillMaxSize())
        return
    }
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
                ShellBackRow(onBack)
                slots.section(sub, Modifier.weight(1f).fillMaxWidth())
            }
            // the top bar scrolls with Oggi, over its time-of-day halo
            st.tab == ShellTab.OGGI -> slots.today(Modifier.fillMaxSize()) {
                ShellTopBar(initials, unread, visuals, tod, onProfileClick, onInbox = { openSection(AppSection.NOTIFICHE) }, lensToggle = lensToggle, start = topBarStart, end = topBarEnd)
            }
            st.tab == ShellTab.ERI -> slots.eri(Modifier.fillMaxSize())
            st.tab == ShellTab.AGENDA -> slots.section(AppSection.CALENDARIO, Modifier.fillMaxSize())
            st.tab == ShellTab.MEMORIE -> slots.section(AppSection.MEMORIE, Modifier.fillMaxSize())
            else -> slots.more(openSection)
        }
    }
}

/** The arrow row above a sub-section: Back returns to the tab it was opened from. */
@Composable
fun ShellBackRow(onBack: () -> Unit) {
    Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.shell_back), tint = BrainTheme.colors.t1)
        }
    }
}

/**
 * Oggi's top bar: 28 dp orb (no halo, time-of-day bias), «ERI Brain», [lensToggle] (SPEC §131: «Modalità Lavoro», where the space
 * switcher was), the bell with the unread badge, the avatar (profiles and settings). [start] and [end] are its side padding.
 */
@Composable
fun ShellTopBar(
    initials: String,
    unread: Int,
    visuals: VoiceVisuals,
    tod: TimeOfDay,
    onProfileClick: () -> Unit,
    onInbox: () -> Unit,
    lensToggle: @Composable () -> Unit = {},
    start: Dp = 20.dp,
    end: Dp = 14.dp,
) {
    val c = BrainTheme.colors
    val notifLabel = stringResource(TodayRes.string.nav_notifications)
    val profileLabel = stringResource(Res.string.nav_profile_settings)
    Row(
        Modifier.fillMaxWidth().padding(start = start, end = end, top = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        VoiceOrb(visuals, size = 28.dp, style = OrbStyle.TopBar.copy(bias = tod.bias))
        Text(stringResource(Res.string.shell_app_name), style = BrainType.cardTitle.copy(fontSize = BrainType.body.fontSize, letterSpacing = BrainType.cardTitle.letterSpacing), color = c.t1,
            maxLines = 1, modifier = Modifier.weight(1f))
        lensToggle()
        // Campanella: le notifiche ricevute (archivio), con le non lette.
        Box(Modifier.size(40.dp).clip(CircleShape).clickable(onClick = onInbox).semantics { contentDescription = notifLabel }, contentAlignment = Alignment.Center) {
            Icon(Icons.Rounded.Notifications, null, tint = c.t1, modifier = Modifier.size(22.dp))
            BrainBadge(unread, Modifier.align(Alignment.TopEnd).offset(x = (-3).dp, y = 6.dp), height = 16.dp)
        }
        Box(
            Modifier.size(34.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape)
                .clickable(onClick = onProfileClick).semantics { contentDescription = profileLabel },
            contentAlignment = Alignment.Center,
        ) { Text(initials, style = BrainType.label.copy(fontSize = BrainType.label.fontSize * 1.04f), color = c.t1) }
    }
}

/** Rail for the inner screen: the same 5 destinations (orb in the middle), then the bell and the avatar. */
@Composable
private fun ShellRail(
    nav: ShellState,
    visuals: VoiceVisuals,
    tod: TimeOfDay,
    initials: String,
    unread: Int,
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
            item(ShellTab.OGGI, stringResource(Res.string.shell_tab_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny)
            item(ShellTab.AGENDA, stringResource(Res.string.nav_agenda), Icons.Outlined.CalendarMonth, Icons.Rounded.CalendarMonth)
            Column(horizontalAlignment = Alignment.CenterHorizontally, modifier = Modifier.padding(vertical = Space.sm)) {
                ShellOrb(visuals, tod, size = 64, onTap = { onTab(ShellTab.ERI) }, onLongPress = onTalk)
                Text(stringResource(Res.string.nav_eri), style = BrainType.navLabel, color = if (nav.tab == ShellTab.ERI) c.t1 else c.t3)
            }
            item(ShellTab.MEMORIE, stringResource(Res.string.nav_memories), Icons.Outlined.Psychology, Icons.Rounded.Psychology)
            val sub = nav.sub
            item(ShellTab.ALTRO, if (sub != null) stringResource(sub.label) else stringResource(Res.string.nav_more), Icons.Outlined.GridView, Icons.Rounded.GridView, badge = unread)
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
            ) { Text(initials, style = BrainType.label, color = c.t1) }
            Spacer(Modifier.navigationBarsPadding())
        }
    }
}
