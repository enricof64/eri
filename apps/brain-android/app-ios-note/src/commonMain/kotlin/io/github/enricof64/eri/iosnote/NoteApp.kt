package io.github.enricof64.eri.iosnote

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.notes.ui.notesFirstRunSubtitle
import io.github.enricof64.eri.notes.ui.notesFirstRunTitle
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.notes.ui.NoProfileScreen
import io.github.enricof64.eri.notes.ui.NoteDates
import io.github.enricof64.eri.notes.ui.NoteSettings
import io.github.enricof64.eri.notes.ui.UtcNoteDates
import io.github.enricof64.eri.notes.ui.NotesApp
import io.github.enricof64.eri.notes.ui.NotesEnv
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screens. */
class NoteAppEnv(
    val repository: BrainRepository,
    /** The notes of one profile: its SQLite file and its sync (iOS side). Closed with [NotesSession.close]. */
    val openSession: suspend (profileId: String) -> NotesSession,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    val devOpen: String? = null,
    val devSearch: String? = null,
    val devNewText: String? = null,
    val devDrawer: Boolean = false,
    val dates: NoteDates = UtcNoteDates,
    val share: ((String, String) -> Unit)? = null,
    val devPreview: Boolean = false,
    val settings: NoteSettings? = null,
    val devScreen: String? = null,
    val devEri: Boolean = false,
)

/** One profile's open notes: what [NotesEnv] needs plus the way to close it. */
class NotesSession(val env: NotesEnv, val close: () -> Unit)

/** ERI Note on iOS: the shared screens (:core:notes) on the active profile. */
@Composable
fun NoteApp(env: NoteAppEnv) {
    BrainTheme(env.settings?.theme ?: ThemeMode.SYSTEM) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        if (active == null) {
            Pairing(env)
            return@BrainTheme
        }
        var session by remember(active.id) { mutableStateOf<NotesSession?>(null) }
        LaunchedEffect(active.id) { session = env.openSession(active.id) }
        DisposableEffect(active.id) { onDispose { session?.close?.invoke() } }
        val s = session ?: return@BrainTheme
        val notes = remember(s) {
            NotesEnv(
                store = s.env.store, sync = s.env.sync, scope = s.env.scope, clock = s.env.clock, newId = s.env.newId,
                devOpen = env.devOpen, devSearch = env.devSearch, devNewText = env.devNewText, dates = env.dates,
                devDrawer = env.devDrawer, share = env.share, devPreview = env.devPreview, remote = s.env.remote,
                settings = env.settings, devScreen = env.devScreen, eri = s.env.eri, devEri = env.devEri, tools = s.env.tools, reachability = s.env.reachability,
            )
        }
        NotesApp(notes)
    }
}

/** First run: the shared onboarding of the other apps (server address and token, QR, sign-in), then the notes. */
@Composable
private fun Pairing(env: NoteAppEnv) {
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
            firstProfileTitle = notesFirstRunTitle(), firstProfileSubtitle = notesFirstRunSubtitle(),
            defaultServerUrl = "", oidcApp = "notes",
        )
    }
}
