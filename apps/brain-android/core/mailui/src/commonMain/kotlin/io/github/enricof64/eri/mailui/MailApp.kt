// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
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
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.account.rememberProfileImporter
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
 * ERI Mail. The gate, in order: the lock ([AppLockController]; while locked NOTHING below is composed, so no mail is drawn or read from
 * the cache, whatever intent or link started the app), then the demo or the active profile, else the shared onboarding with a visible
 * «Try the demo» that needs no server. Everything below the gate reads through [MailSession].
 */
@Composable
fun MailApp(env: MailAppEnv, ownTheme: Boolean = false) {
    // Android: the host's BrainAppTheme already follows the system and the person's choice, so the app never forces a theme.
    // A host without such a wrapper passes ownTheme = true to get the system theme from here.
    if (ownTheme) BrainTheme(ThemeMode.SYSTEM) { MailGate(env) } else MailGate(env)
}

@Composable
private fun MailGate(env: MailAppEnv) {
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

/** The only thing drawn while the app is locked. Public so the host's screenshot test can draw it. */
@Composable
fun LockScreen(lock: AppLockController, reason: LockReason) {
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

/** First run: the shared onboarding of the other apps (address and token, QR) plus the demo, which needs no server. */
@Composable
private fun Pairing(env: MailAppEnv, onDemo: () -> Unit) {
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val toast = rememberToaster()
    val notShared = stringResource(Res.string.eri_profile_not_shared)
    // the same-key share the other ERI apps use: ERI Brain asks the person before it hands the sign-in over; null when it is not installed
    val importProfile = rememberProfileImporter(env.sharingPackage) { shared -> if (shared != null) invite = shared else toast(notShared) }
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
            // «Accedi con <provider>» (SPEC §94.6): the redirect of this app is eri://oauth/callback/mail (docs/dev/eri-mail-app.md)
            defaultServerUrl = "", oidcApp = MAIL_OIDC_APP,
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

/** Builds the session of [profileId] (or the demo) once, stops it when it goes away, then draws the mail. */
@Composable
private fun SessionHost(env: MailAppEnv, profileId: String, demo: Boolean, onLeave: () -> Unit) {
    val scope = rememberCoroutineScope()
    // the reads and the SQLite cache run off the main thread; the screens only collect StateFlows
    val work = remember(profileId, demo) { CoroutineScope(SupervisorJob() + Dispatchers.Default) }
    DisposableEffect(work) { onDispose { work.cancel() } }
    var failed by remember(profileId, demo) { mutableStateOf(false) }
    val session by produceState<MailSession?>(null, profileId, demo) {
        value = if (demo) MailSession.demo(work, env.nowMs)
        else runCatching { MailSession.live(env.repository, env.cacheFor, work, env.nowMs) }.onFailure { failed = true }.getOrNull()
    }
    DisposableEffect(session) { onDispose { session?.stop() } }
    // signing out: stop every read first, then delete the saved mail and the profile (removing the profile leaves the composition, so it goes last)
    val leave: () -> Unit = {
        if (!demo) {
            session?.stop()
            work.cancel()
            scope.launch { MailSignOut(env.repository, env.onSignedOut, beforeSignOut = env.beforeSignOut).run(profileId) }
        }
        onLeave()
    }
    val s = session
    if (s == null) {
        if (failed) Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing), contentAlignment = Alignment.Center) {
            TextButton(onClick = leave) { Text(stringResource(Res.string.sign_out), style = BrainType.label, color = BrainTheme.colors.t2) }
        } else Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = BrainTheme.colors.t2, strokeWidth = 2.dp) }
        return
    }
    MailRoot(env, s, onLeave = leave)
}
