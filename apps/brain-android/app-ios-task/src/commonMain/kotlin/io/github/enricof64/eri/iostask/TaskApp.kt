// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iostask

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.tasks.ui.TasksApp
import io.github.enricof64.eri.tasks.ui.tasksAppTitle
import io.github.enricof64.eri.tasks.ui.tasksFirstRunSubtitle
import io.github.enricof64.eri.tasks.ui.TasksEnv
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screens. */
class TaskAppEnv(
    val repository: BrainRepository,
    /** The tasks of one profile: its SQLite file and its sync (iOS side). Closed with [TasksSession.close]. */
    val openSession: suspend (profileId: String) -> TasksSession,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** No profile (never paired, or signed out): the widget must forget the last person's tasks (SPEC §471). */
    val onUnpaired: () -> Unit = {},
)

/** One profile's open tasks: what [TasksEnv] needs plus the way to close it. */
class TasksSession(val env: TasksEnv, val close: () -> Unit, val prepare: suspend () -> Unit = {})

/** ERI Task on iOS: the shared screens (:core:tasks) on the active profile. */
@Composable
fun TaskApp(env: TaskAppEnv) {
    // The assistant's name is per person (`/v1/me`): cached in the profile, refreshed when the profile changes, provided to every shared string.
    val nameProfiles by env.repository.profiles.state.collectAsState()
    val nameActive = nameProfiles.active
    // back from the background: the name may have been changed on another device or on the web
    val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
    LaunchedEffect(nameActive?.id, resumes.intValue) { nameActive?.id?.let { env.repository.refreshAssistantName(it) } }
    val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, nameActive?.assistantName, "ERI")
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
    BrainTheme(ThemeMode.SYSTEM) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        if (active == null) {
            LaunchedEffect(Unit) { env.onUnpaired() }
            Pairing(env)
            return@BrainTheme
        }
        var session by remember(active.id) { mutableStateOf<TasksSession?>(null) }
        LaunchedEffect(active.id) { val s = env.openSession(active.id); s.prepare(); session = s }
        DisposableEffect(active.id) { onDispose { session?.close?.invoke() } }
        val s = session ?: return@BrainTheme
        TasksApp(s.env)
    }
    }
}

/** First run: the shared onboarding of the other apps (server address and token, QR, sign-in), then the tasks. */
@Composable
private fun Pairing(env: TaskAppEnv) {
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    var invite by remember { mutableStateOf<io.github.enricof64.eri.shared.profile.ProfileInvite?>(null) }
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
            firstProfileTitle = tasksAppTitle(), firstProfileSubtitle = tasksFirstRunSubtitle(),
            defaultServerUrl = "", oidcApp = "tasks",
        )
    }
}
