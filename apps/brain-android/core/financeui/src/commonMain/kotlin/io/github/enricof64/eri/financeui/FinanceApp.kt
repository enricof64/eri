// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedButton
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
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.FinanceSection
import io.github.enricof64.eri.finance.FinanceStatus
import io.github.enricof64.eri.finance.visibleSections
import io.github.enricof64.eri.financeui.resources.*
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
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
 * ERI Finance. The gate, in order: the lock (a placeholder hook), then the demo or the active profile, else the shared onboarding with
 * a visible «Try the demo» that needs no server. Everything below the gate reads through [FinanceSession].
 */
@Composable
fun FinanceApp(env: FinanceAppEnv) {
    BrainTheme(ThemeMode.SYSTEM) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        var unlocked by remember { mutableStateOf(!env.appLock.enabled) }
        if (!unlocked) {
            LockScreen(env.appLock) { unlocked = true }
            return@BrainTheme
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
}

@Composable
private fun LockScreen(lock: AppLock, onUnlocked: () -> Unit) {
    val scope = rememberCoroutineScope()
    LaunchedEffect(lock) { if (lock.unlock()) onUnlocked() }
    Column(Modifier.fillMaxSize().padding(Space.xl), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(stringResource(Res.string.lock_title), style = BrainType.cardTitle, color = BrainTheme.colors.t1)
        Button(onClick = { scope.launch { if (lock.unlock()) onUnlocked() } }, modifier = Modifier.padding(top = Space.lg)) { Text(stringResource(Res.string.lock_unlock)) }
    }
}

/** First run: the shared onboarding of the other apps (address and token, QR, sign-in) plus the demo, which needs no server. */
@Composable
private fun Pairing(env: FinanceAppEnv, onDemo: () -> Unit) {
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val toast = rememberToaster()
    val scan = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> toast(p.reason)
            }
            QrScanResult.CameraDenied -> toast("Camera")
            QrScanResult.Cancelled -> Unit
        }
    }
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        OnboardingScreen(
            vm = vm, isFirstProfile = true, onDone = {}, onBack = null, onScanQr = scan, invite = invite,
            firstProfileTitle = stringResource(Res.string.app_title), firstProfileSubtitle = stringResource(Res.string.first_run_subtitle),
            // no «Accedi con <provider>» yet: the server registers the redirect per app (docs/dev/eri-finance-app.md, open items)
            defaultServerUrl = "", oidcApp = null,
            // visible, below the QR button: a reviewer or a curious person gets into the app without any server
            extraAction = {
                Column(Modifier.fillMaxWidth().padding(top = Space.md), horizontalAlignment = Alignment.CenterHorizontally) {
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
            // the cached figures go first and synchronously: removing the profile leaves the composition, which cancels [scope]
            env.onSignedOut(profileId)
            scope.launch { env.repository.profiles.remove(profileId) }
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
    Shell(env, s, onLeave = leave)
}

@Composable
private fun Shell(env: FinanceAppEnv, session: FinanceSession, onLeave: () -> Unit) {
    var reload by remember { mutableStateOf(0) }
    val status by produceState<FinanceLoad<FinanceStatus>>(FinanceLoad.Loading, session, reload) {
        value = FinanceLoad.Loading
        value = session.repo.status()
    }
    val detail by session.portfolio.state.collectAsState()
    val open = detail.detail
    env.backHandler(open != null) { session.portfolio.close() }
    val loaded = status
    // an unlinked / switched-off server shows its reason full screen; the demo has its own data and never asks the server
    val sections = visibleSections((loaded as? FinanceLoad.Ready)?.data, demo = session.demo)
    var scopeSel by rememberSaveable { mutableStateOf(FinanceSection.HOME.name) }
    val current = FinanceSection.entries.firstOrNull { it.name == scopeSel }?.takeIf { it in sections } ?: FinanceSection.HOME
    Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.sm)) {
            Text(stringResource(Res.string.app_title), style = BrainType.screenTitle, color = BrainTheme.colors.t1)
            if (session.demo) Text(stringResource(Res.string.demo_banner), style = BrainType.meta, color = BrainTheme.colors.amber, modifier = Modifier.padding(top = Space.xs))
            if (sections.size > 1 && open == null) {
                Segmented(sections, current, { if (it == FinanceSection.HOME) stringResource(Res.string.scope_personal) else stringResource(Res.string.scope_family) }, { scopeSel = it.name }, Modifier.fillMaxWidth().padding(top = Space.sm))
            }
        }
        Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.sm), verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
            when {
                loaded is FinanceLoad.Loading && !session.demo -> Box(Modifier.fillMaxWidth().padding(Space.xxl), contentAlignment = Alignment.Center) {
                    CircularProgressIndicator(color = BrainTheme.colors.t2, strokeWidth = 2.dp)
                }
                loaded is FinanceLoad.Unavailable && !session.demo -> StateCard(loaded.reason, onRetry = { reload++ })
                loaded is FinanceLoad.Ready && !session.demo && !loaded.data.enabled -> StateCard(io.github.enricof64.eri.finance.FinanceReason.DISABLED, onRetry = { reload++ })
                open != null -> DetailScreen(session, open)
                current == FinanceSection.FAMILY -> FamilyScreen(session)
                else -> HomeScreen(session, session.portfolio::open)
            }
            if (open == null) {
                TextButton(onClick = onLeave, modifier = Modifier.padding(top = Space.md)) {
                    Text(stringResource(if (session.demo) Res.string.demo_exit else Res.string.sign_out), style = BrainType.label, color = BrainTheme.colors.t2)
                }
                if (!session.demo) Text(stringResource(Res.string.sign_out_hint), style = BrainType.meta, color = BrainTheme.colors.t3)
            }
        }
    }
}
