// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AccountBalance
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.PieChart
import androidx.compose.material.icons.rounded.Timeline
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.runtime.CompositionLocalProvider
import io.github.enricof64.eri.finance.visibleTabs
import io.github.enricof64.eri.finance.CashTabMode
import io.github.enricof64.eri.finance.cashTabMode
import io.github.enricof64.eri.ui.components.BrainTabBar
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.theme.PhoneColumnMaxWidth
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceSection
import io.github.enricof64.eri.finance.FinanceStatus
import io.github.enricof64.eri.finance.isOn
import io.github.enricof64.eri.finance.offReason
import io.github.enricof64.eri.finance.supports
import io.github.enricof64.eri.finance.visibleSections
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.account.rememberProfileImporter
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.components.BrainTopBar
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.ThemeMode
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * ERI Finance. The gate, in order: the lock ([AppLockController]; while locked NOTHING below is composed, so no figure is ever drawn or
 * read from the cache, whatever intent or link started the app), then the demo or the active profile, else the shared onboarding with
 * a visible «Try the demo» that needs no server. Everything below the gate reads through [FinanceSession].
 */
@Composable
fun FinanceApp(env: FinanceAppEnv, maxContentWidth: androidx.compose.ui.unit.Dp = androidx.compose.ui.unit.Dp.Unspecified, ownTheme: Boolean = false) {
    // Android: the host's BrainAppTheme already follows the system (and the person's choice), so the app never forces a theme.
    // iOS has no such wrapper and passes ownTheme = true to get the system theme from here.
    if (ownTheme) BrainTheme(ThemeMode.SYSTEM, maxContentWidth = maxContentWidth) { FinanceGate(env) } else FinanceGate(env)
}

@Composable
private fun FinanceGate(env: FinanceAppEnv) {
    var ready by remember { mutableStateOf(false) }
    LaunchedEffect(Unit) { env.devPrepare(); ready = true }
    if (!ready) return
    val lockState by env.appLock.state.collectAsState()
    (lockState as? LockState.Locked)?.let { locked ->
        LockScreen(env.appLock, locked.reason)
        return
    }
    var demo by rememberSaveable { mutableStateOf(env.startInDemo) }
    val profiles by env.repository.profiles.state.collectAsState()
    val active = profiles.active
    when {
        demo -> SessionHost(env, "demo", demo = true, onLeave = { demo = false })
        active == null -> Pairing(env, onDemo = { demo = true })
        else -> SessionHost(env, active.id, demo = false, onLeave = {})
    }
}

@Composable
private fun LockScreen(lock: AppLockController, reason: LockReason) {
    val scope = rememberCoroutineScope()
    val prompt = LockPrompt(stringResource(Res.string.lock_prompt_title), stringResource(Res.string.lock_prompt_reason))
    // the system prompt opens by itself on a cold start and when the idle time ran out; after a cancel or a refusal the person taps Unlock
    LaunchedEffect(reason) { if (reason == LockReason.START || reason == LockReason.IDLE || reason == LockReason.MANUAL) lock.unlock(prompt) }
    val notAvailable = reason == LockReason.NOT_AVAILABLE
    Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(Space.xl), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(Res.string.lock_title), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
        Text(
            stringResource(when (reason) {
                LockReason.NOT_AVAILABLE -> Res.string.lock_not_available_body
                LockReason.FAILED -> Res.string.lock_failed_body
                else -> Res.string.lock_body
            }),
            style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.sm),
        )
        if (!notAvailable) {
            Button(onClick = { scope.launch { lock.unlock(prompt) } }, modifier = Modifier.padding(top = Space.lg)) { Text(stringResource(Res.string.lock_unlock)) }
        } else {
            // a conscious choice, never a silent fallback: the lock turns OFF and the settings say so
            OutlinedButton(onClick = lock::continueWithoutLock, modifier = Modifier.padding(top = Space.lg)) { Text(stringResource(Res.string.lock_continue_without)) }
        }
    }
}

/** Settings: the lock toggle and the idle time. Only drawn while unlocked (the whole gate is), so a locked app cannot be switched off. */
@Composable
internal fun PrivacySettings(lock: AppLockController, screenshots: io.github.enricof64.eri.ui.privacy.ScreenshotPolicy? = null, switcher: SwitcherPrivacy? = null) {
    val config by lock.config.collectAsState()
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Text(stringResource(Res.string.privacy_title), style = BrainType.label, color = BrainTheme.colors.t2)
        Row(Modifier.fillMaxWidth().padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.privacy_lock_toggle), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
            Switch(checked = config.enabled, onCheckedChange = lock::setEnabled)
        }
        Text(stringResource(Res.string.privacy_lock_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
        if (config.enabled) {
            Segmented(
                AppLockController.IDLE_CHOICES_MS, config.idleTimeoutMs,
                { ms -> when (ms) { 0L -> stringResource(Res.string.privacy_idle_now); 60_000L -> stringResource(Res.string.privacy_idle_1m); 300_000L -> stringResource(Res.string.privacy_idle_5m); else -> stringResource(Res.string.privacy_idle_15m) } },
                lock::setIdleTimeoutMs, Modifier.fillMaxWidth().padding(top = Space.sm),
            )
            Text(stringResource(Res.string.privacy_idle_hint), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.xs))
        }
        if (screenshots != null) {
            val allowed by screenshots.allowed.collectAsState()
            Row(Modifier.fillMaxWidth().padding(top = Space.md), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.privacy_screenshots_toggle), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
                Switch(checked = allowed, onCheckedChange = screenshots::setAllowed)
            }
            Text(stringResource(Res.string.privacy_screenshots_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
        }
        if (switcher != null) {
            val on by switcher.enabled.collectAsState()
            Row(Modifier.fillMaxWidth().padding(top = Space.md), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.privacy_switcher_toggle), style = BrainType.body, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
                Switch(checked = on, onCheckedChange = switcher::setEnabled)
            }
            Text(stringResource(Res.string.privacy_switcher_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
        }
    }
}

/** First run: the shared onboarding of the other apps (address and token, QR, sign-in) plus the demo, which needs no server. */
@Composable
private fun Pairing(env: FinanceAppEnv, onDemo: () -> Unit) {
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val toast = rememberToaster()
    val notShared = stringResource(Res.string.eri_profile_not_shared)
    val cameraDenied = stringResource(Res.string.qr_camera_denied)
    // the same-key share the other ERI apps use: ERI Brain asks the person before it hands the sign-in over; null when it is not installed
    val importProfile = rememberProfileImporter(env.sharingPackage) { shared -> if (shared != null) invite = shared else toast(notShared) }
    val scan = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> toast(p.reason)
            }
            QrScanResult.CameraDenied -> toast(cameraDenied)
            QrScanResult.Cancelled -> Unit
        }
    }
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        OnboardingScreen(
            vm = vm, isFirstProfile = true, onDone = {}, onBack = null, onScanQr = scan, invite = invite,
            firstProfileTitle = stringResource(Res.string.app_title), firstProfileSubtitle = stringResource(Res.string.first_run_subtitle),
            // «Accedi con <provider>» (SPEC §94.6): the redirect of this app is eri://oauth/callback/finance (docs/operate/finance-app-login.md)
            defaultServerUrl = "", oidcApp = FINANCE_OIDC_APP,
            // visible, below the QR button: a reviewer or a curious person gets into the app without any server
            extraAction = {
                Column(Modifier.fillMaxWidth().padding(top = Space.md), horizontalAlignment = Alignment.CenterHorizontally) {
                    if (importProfile != null) {
                        OutlinedButton(onClick = importProfile, modifier = Modifier.fillMaxWidth().padding(bottom = Space.md)) { Text(stringResource(Res.string.use_eri_profile)) }
                        Text(stringResource(Res.string.use_eri_profile_hint), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(bottom = Space.md))
                    }
                    OutlinedButton(onClick = onDemo, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.demo_try)) }
                    Text(stringResource(Res.string.demo_try_hint), style = BrainType.meta, color = BrainTheme.colors.t3, modifier = Modifier.padding(top = Space.xs))
                }
            },
        )
    }
}

/** Builds the session of [profileId] (or the demo) once, stops it when it goes away, then draws the shell. */
@Composable
private fun SessionHost(env: FinanceAppEnv, profileId: String, demo: Boolean, onLeave: () -> Unit) {
    val scope = rememberCoroutineScope()
    // the reads and the SQLite cache run off the main thread; the screens only collect StateFlows
    val work = remember(profileId, demo) { CoroutineScope(SupervisorJob() + Dispatchers.Default) }
    DisposableEffect(work) { onDispose { work.cancel() } }
    var failed by remember(profileId, demo) { mutableStateOf(false) }
    val session by produceState<FinanceSession?>(null, profileId, demo) {
        value = if (demo) FinanceSession.demo(work, env.nowMs)
        else runCatching { FinanceSession.live(env.repository, env.cacheFor, work, env.nowMs) }.onFailure { failed = true }.getOrNull()
    }
    DisposableEffect(session) { onDispose { session?.stop() } }
    // signing out: stop every read first, then delete the profile and its cached figures (the cache also survives a late write)
    val leave: () -> Unit = {
        if (!demo) {
            session?.stop()
            work.cancel()
            // cached figures first, then the server revokes this device's token (bounded), then the profile and token are removed:
            // removing the profile leaves the composition, which cancels [scope], so it goes last
            scope.launch { FinanceSignOut(env.repository, env.onSignedOut).run(profileId) }
        }
        onLeave()
    }
    val s = session
    if (s == null) {
        // a profile without a usable token must not leave a spinner forever: say it and offer the way out
        if (failed) Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing), contentAlignment = Alignment.Center) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                StateCard(io.github.enricof64.eri.finance.FinanceReason.AUTH, onRetry = {})
                TextButton(onClick = leave) { Text(stringResource(Res.string.sign_out), style = BrainType.label, color = BrainTheme.colors.t2) }
            }
        } else Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = BrainTheme.colors.t2, strokeWidth = 2.dp) }
        return
    }
    val profiles by env.repository.profiles.state.collectAsState()
    val demoName = stringResource(Res.string.demo_profile_name)
    val account = if (demo) FinanceAccount(demoName, stringResource(Res.string.demo_profile_detail))
        else profiles.profiles.firstOrNull { it.id == profileId }.let { FinanceAccount((it?.displayName ?: it?.name).orEmpty().ifBlank { stringResource(Res.string.app_title) }, it?.serverUrl.orEmpty()) }
    Shell(env, s, account, onLeave = leave)
}

@Composable
private fun Shell(env: FinanceAppEnv, session: FinanceSession, account: FinanceAccount, onLeave: () -> Unit) {
    var settings by rememberSaveable { mutableStateOf(false) }
    var about by rememberSaveable { mutableStateOf(false) }
    var reload by remember { mutableStateOf(0) }
    val status by produceState<FinanceLoad<FinanceStatus>>(FinanceLoad.Loading, session, reload) {
        value = FinanceLoad.Loading
        value = session.repo.status()
    }
    val detail by session.portfolio.state.collectAsState()
    val open = detail.detail
    val hidden by env.amounts.hidden.collectAsState()
    env.backHandler(settings) { settings = false }
    env.backHandler(open != null && !settings) { session.portfolio.close() }
    val loaded = status
    // an unlinked / switched-off server shows its reason full screen; the demo has its own data and never asks the server
    val sections = visibleSections((loaded as? FinanceLoad.Ready)?.data, demo = session.demo)
    var scopeSel by rememberSaveable { mutableStateOf(FinanceSection.HOME.name) }
    val current = FinanceSection.entries.firstOrNull { it.name == scopeSel }?.takeIf { it in sections } ?: FinanceSection.HOME
    val tabs = visibleTabs((loaded as? FinanceLoad.Ready)?.data, current, demo = session.demo)
    var destSel by rememberSaveable { mutableStateOf(FinanceDest.OVERVIEW.name) }
    // the cash-flow layer decides where the Plan and the Investments live (see FinanceNav): inside Budget / its own place, or the wrapper layout
    val budgetOn = cashTabMode((loaded as? FinanceLoad.Ready)?.data, current, session.demo) == CashTabMode.BUDGET
    val dest = FinanceNav.resolve(destSel, tabs, budgetOn)
    // one scroll position per scope and destination: a tab opens at its top the first time and is found where it was left (also after an account detail)
    val listStates = FinanceSection.entries.associateWith { sc -> FinanceDest.entries.associateWith { rememberLazyListState() } }
    val listState = listStates.getValue(current).getValue(dest)
    val body = when {
        loaded is FinanceLoad.Loading && !session.demo -> ShellBody.LOADING
        loaded is FinanceLoad.Unavailable && !session.demo -> ShellBody.UNAVAILABLE
        loaded is FinanceLoad.Ready && !session.demo && !loaded.data.isOn -> ShellBody.OFF
        open != null -> ShellBody.DETAIL
        else -> ShellBody.TABS
    }
    CompositionLocalProvider(LocalAmountsHidden provides hidden) {
    Box(Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        // wide screens: the content is a readable column (the bar below stays full width)
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.TopCenter) {
        Column(Modifier.widthIn(max = PhoneColumnMaxWidth).fillMaxSize()) {
            // at a large system font the scope pill, the eye and the avatar leave no room for the title («ERI Fin…»): the pill moves to its own row below
            val bigText = LocalDensity.current.fontScale >= LARGE_FONT_SCALE
            val controls: @Composable RowScope.() -> Unit = {
                if (open == null && sections.size > 1 && !bigText) ScopePill(sections, current, { scopeSel = it.name })
                HideAmountsButton(hidden, env.amounts::toggle)
                FinanceProfileButton(account, session.demo, { settings = true }, { about = true }, onLeave)
            }
            if (open != null) BrainTopBar(stringResource(Res.string.accounts_title), onBack = session.portfolio::close, backLabel = stringResource(Res.string.back), actions = controls)
            else BrainTopBar(stringResource(Res.string.app_title), actions = controls)
            if (open == null && sections.size > 1 && bigText) Row(Modifier.padding(horizontal = Space.xs)) { ScopePill(sections, current, { scopeSel = it.name }) }
            if (session.demo) Text(stringResource(Res.string.demo_banner), style = BrainType.meta, color = BrainTheme.colors.amber, modifier = Modifier.padding(horizontal = Space.margin, vertical = Space.xs))
            val lazy = Modifier.weight(1f).fillMaxWidth()
            when (body) {
                ShellBody.DETAIL -> DetailScreen(session, open!!, lazy)
                else -> LazyColumn(lazy, state = listState, verticalArrangement = Arrangement.spacedBy(Space.cardGap), contentPadding = PaddingValues(horizontal = Space.margin, vertical = Space.sm)) {
                    item {
                        when (body) {
                            ShellBody.LOADING -> LoadingSkeleton()
                            ShellBody.UNAVAILABLE -> StateCard((loaded as FinanceLoad.Unavailable).reason, onRetry = { reload++ })
                            ShellBody.OFF -> StateCard((loaded as FinanceLoad.Ready<FinanceStatus>).data.offReason(), onRetry = { reload++ })
                            else -> TabsHost(session, (loaded as? FinanceLoad.Ready)?.data, current, dest, session.portfolio::open, env.backHandler, listState = listState, onGoto = { t -> destSel = FinanceNav.destOf(t, budgetOn).name })
                        }
                    }
                }
            }
        }
        }
        if (body == ShellBody.TABS && FinanceNav.barVisible(tabs, budgetOn)) {
            val on = FinanceNav.destinations(tabs, budgetOn)
            BrainTabBar(on.map { navSlot(it) }, on.indexOf(dest), { destSel = on[it].name })
        }
    }
    // the page may ask for cards (sync, renew, remove) only where the server says it takes the app's writes; the demo answers them itself
    val writes = session.demo || ((loaded as? FinanceLoad.Ready)?.data?.supports(io.github.enricof64.eri.finance.FinanceCapability.APP_WRITES) == true)
    if (settings) FinanceSettingsScreen(env.appLock, session, writes, env.screenshots, env.switcher, env.backHandler) { settings = false }
    if (about) FinanceAboutDialog(env.version) { about = false }
    }
    }
}

/** From this system font scale the top bar gives the scope pill its own row. */
private const val LARGE_FONT_SCALE = 1.3f

private enum class ShellBody { LOADING, UNAVAILABLE, OFF, DETAIL, TABS }

@Composable
private fun navSlot(d: FinanceDest): NavSlot = when (d) {
    FinanceDest.OVERVIEW -> NavSlot(stringResource(Res.string.tab_overview), Icons.Rounded.Dashboard)
    FinanceDest.BUDGET -> NavSlot(stringResource(Res.string.bg_tab_budget), Icons.Rounded.PieChart)
    FinanceDest.PLAN -> NavSlot(stringResource(Res.string.tab_plan), Icons.Rounded.Timeline)
    FinanceDest.INVESTMENTS -> NavSlot(stringResource(Res.string.tab_investments), Icons.AutoMirrored.Rounded.TrendingUp)
    FinanceDest.ASSETS -> NavSlot(stringResource(Res.string.tab_beni), Icons.Rounded.AccountBalance)
}
