// SPDX-License-Identifier: MPL-2.0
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
import io.github.enricof64.eri.notes.ui.notesLogoutBody
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import kotlinx.coroutines.flow.MutableStateFlow
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.PhoneColumnMaxWidth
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
    /** DEBUG SEAM: open the «Remind me» dialog when a note opens. */
    val devRemind: Boolean = false,
    /** Change token, log out, switch profile (SPEC §409); null = no account card (tests). */
    val accounts: AccountManager? = null,
    /** What logging out means for the notes ([io.github.enricof64.eri.notes.ui.NotesLogoutHooks]). */
    val logoutHooks: LogoutHooks = NoLogoutHooks,
    /** The sessions that are open now, for [logoutHooks]. */
    val sessions: OpenNoteSessions = OpenNoteSessions(),
    /** No profile (never paired, or signed out): the widget must forget the last person's notes (SPEC §471). */
    val onUnpaired: () -> Unit = {},
)

/** The opened [NotesSession]s by profile id: the logout hooks count and sync the unsent notes of the one the person leaves. */
class OpenNoteSessions {
    private val open = mutableMapOf<String, NotesSession>()
    fun put(profileId: String, s: NotesSession) { open[profileId] = s }
    fun remove(profileId: String, s: NotesSession?) { if (open[profileId] === s) open.remove(profileId) }
    fun get(profileId: String): NotesSession? = open[profileId]
}

private object NoLogoutHooks : LogoutHooks {
    override suspend fun unsynced(profile: Profile) = 0
    override suspend fun syncNow(profile: Profile) = 0
    override val canKeepLocal = false
    override suspend fun cleanup(profile: Profile, keepLocal: Boolean) = Unit
}

/** One profile's open notes: what [NotesEnv] needs plus the way to close it. */
class NotesSession(val env: NotesEnv, val close: () -> Unit)

/** ERI Note on iOS: the shared screens (:core:notes) on the active profile. */
@Composable
fun NoteApp(env: NoteAppEnv) {
    // The assistant's name is per person (`/v1/me`): cached in the profile, refreshed when the profile changes, provided to every shared string.
    val nameProfiles by env.repository.profiles.state.collectAsState()
    val nameActive = nameProfiles.active
    // back from the background: the name may have been changed on another device or on the web
    val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
    LaunchedEffect(nameActive?.id, resumes.intValue) { nameActive?.id?.let { env.repository.refreshAssistantName(it) } }
    val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, nameActive?.assistantName, "ERI")
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
    BrainTheme(env.settings?.theme ?: ThemeMode.SYSTEM, maxContentWidth = PhoneColumnMaxWidth) {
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
        var session by remember(active.id) { mutableStateOf<NotesSession?>(null) }
        LaunchedEffect(active.id) { session = env.openSession(active.id).also { env.sessions.put(active.id, it) } }
        DisposableEffect(active.id) { onDispose { env.sessions.remove(active.id, session); session?.close?.invoke() } }
        val s = session ?: return@BrainTheme
        val account = remember(env.accounts) { env.accounts?.let { AccountViewModel(it, env.logoutHooks) } }
        val notes = remember(s) {
            NotesEnv(
                store = s.env.store, sync = s.env.sync, scope = s.env.scope, clock = s.env.clock, newId = s.env.newId,
                devOpen = env.devOpen, devSearch = env.devSearch, devNewText = env.devNewText, dates = env.dates,
                devDrawer = env.devDrawer, share = env.share, devPreview = env.devPreview, remote = s.env.remote,
                settings = env.settings, devScreen = env.devScreen, eri = s.env.eri, devEri = env.devEri, tools = s.env.tools, reachability = s.env.reachability,
                reminders = s.env.reminders, openRequests = s.env.openRequests, devRemind = env.devRemind, wiki = s.env.wiki,
                accountCard = account?.let { vm ->
                    {
                        val online = (s.env.reachability?.onlineFlow ?: remember { MutableStateFlow(true) }).collectAsState().value
                        val last = s.env.sync?.status?.collectAsState()?.value?.lastSyncAt
                        AccountSection(vm, online, lastSyncAt = last?.let { it * 1000 })
                    }
                },
            )
        }
        if (account == null) NotesApp(notes)
        else {
            // the banner when the server refuses the token; the dialogs (change token, log out) once, at the root
            WithTokenBanner(account) { NotesApp(notes) }
            AccountDialogs(account, secondBrainPackage = null, logoutBody = notesLogoutBody())
        }
    }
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
