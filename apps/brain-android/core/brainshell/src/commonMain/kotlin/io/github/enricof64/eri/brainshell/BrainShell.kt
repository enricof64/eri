// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.outlined.CalendarMonth
import androidx.compose.material.icons.outlined.GridView
import androidx.compose.material.icons.outlined.Psychology
import androidx.compose.material.icons.outlined.WbSunny
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.Notifications
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.IconButton
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import io.github.enricof64.eri.brainshell.sections.AgendaScreen
import io.github.enricof64.eri.brainshell.sections.CallsScreen
import io.github.enricof64.eri.brainshell.sections.ContactsScreen
import io.github.enricof64.eri.brainshell.sections.FilesScreen
import io.github.enricof64.eri.brainshell.sections.GraphScreen
import io.github.enricof64.eri.brainshell.sections.FinanceScreen
import io.github.enricof64.eri.brainshell.sections.HealthScreen
import io.github.enricof64.eri.brainshell.sections.SystemScreen
import io.github.enricof64.eri.brainshell.sections.WikiScreen
import io.github.enricof64.eri.brainshell.sections.AgendaReminders
import io.github.enricof64.eri.brainshell.sections.AgendaRemindersCard
import io.github.enricof64.eri.brainshell.sections.JournalScreen
import io.github.enricof64.eri.brainshell.news.NewsController
import io.github.enricof64.eri.brainshell.news.NewsFeedRepository
import io.github.enricof64.eri.brainshell.news.NewsHooks
import io.github.enricof64.eri.brainshell.news.NewsView
import io.github.enricof64.eri.brainshell.sections.NewsImages
import io.github.enricof64.eri.brainshell.sections.NewsScreen
import io.github.enricof64.eri.brainshell.sections.SectionsNewsRemote
import io.github.enricof64.eri.brainshell.sections.StorageNewsKv
import io.github.enricof64.eri.brainshell.sections.MemoriesScreen
import io.github.enricof64.eri.brainshell.sections.MoreScreen
import io.github.enricof64.eri.brainshell.sections.appSection
import io.github.enricof64.eri.brainshell.sections.NotificationsScreen
import io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend
import io.github.enricof64.eri.brainshell.sections.SectionDates
import io.github.enricof64.eri.brainshell.sections.SettingsWebCard
import io.github.enricof64.eri.brainshell.sections.SectionLoaders
import io.github.enricof64.eri.brainshell.sections.SectionsBackend
import io.github.enricof64.eri.ui.components.BrainBadge
import io.github.enricof64.eri.ui.components.BrainNavBar
import io.github.enricof64.eri.ui.components.NavOrb
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.VoiceVisuals
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.TimeOfDay
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatFull
import io.github.enricof64.eri.chatui.ChatRoot
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.ShellFrame
import io.github.enricof64.eri.brainshell.nav.ShellOrb
import io.github.enricof64.eri.brainshell.nav.ShellSlots
import io.github.enricof64.eri.brainshell.nav.SectionContent
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.nav.SectionScreens
import io.github.enricof64.eri.brainshell.nav.ShellBackRow
import io.github.enricof64.eri.brainshell.nav.ShellTopBar
import io.github.enricof64.eri.brainshell.voice.VoiceHost
import io.github.enricof64.eri.brainshell.voice.VoiceOverlay
import io.github.enricof64.eri.brainshell.voice.VoicePlatform
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.rememberChatHost
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.today.RepositoryTodayBackend
import io.github.enricof64.eri.today.TodayBackend
import io.github.enricof64.eri.today.TodayController
import io.github.enricof64.eri.today.TodayScreen
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.ThemeMode
import androidx.compose.material.icons.rounded.Contrast
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainSegmented
import org.jetbrains.compose.resources.stringArrayResource
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** What the platform side gives the shell (everything the common code cannot create itself). */
class BrainShellEnv(
    val repository: BrainRepository,
    val accounts: AccountManager,
    val hello: () -> ClientMessage.Hello,
    /** The app version shown in Settings. */
    val appVersion: String,
    /** The iOS audio for the voice (the long-press of the orb, the microphone of the chat); null = no voice. */
    val voicePlatform: VoicePlatform? = null,
    val logoutHooks: LogoutHooks = NoLocalDataLogoutHooks,
    /** DEBUG SEAM: another chat backend (the scripted fixture). */
    val chatBackend: (BrainRepository) -> ChatBackend = { RepositoryChatBackend(it) },
    /** DEBUG SEAM: opens this memory in Memorie at start (with `-eriDevTab memories`). */
    val devOpenMemory: String? = null,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** The sections of «Altro», Agenda and Memorie read through this (a seam for tests and the dev fixture). */
    val sections: (BrainRepository) -> SectionsBackend = { RepositorySectionsBackend(it) },
    /** Small preferences (the theme); null = not remembered. */
    val prefs: KeyValueStorage? = null,
    /** «Oggi» reads through this (a seam for the dev fixture). */
    val todayBackend: (BrainRepository) -> TodayBackend = { RepositoryTodayBackend(it) { hello().lang } },
    /** Today's local date `YYYY-MM-DD`; the platform knows the time zone, the default is UTC. */
    val today: () -> String = { SectionDates.utcDate(kotlin.time.Clock.System.now().epochSeconds) },
    /** The unlock in front of an «Approve» in the chat tab (Face ID, Touch ID or the passcode); null = the card offers «Deny» only. */
    val approvalGate: io.github.enricof64.eri.chatui.code.ApprovalGate? = null,
    /** The chat tab's offline copy and queue of waiting messages, per profile id (SPEC §392); null = none. */
    val chatOffline: ((profileId: String) -> io.github.enricof64.eri.chatui.offline.OfflineStores)? = null,
    /** Drops the offline data of profiles that no longer exist. */
    val chatOfflineRetain: ((profileIds: Collection<String>) -> Unit)? = null,
    /** Last-seen times of the chats (the «unread» dot of the list); null = kept in memory only. */
    val chatSeen: ((profileId: String) -> io.github.enricof64.eri.chatui.ChatSeenStore)? = null,
    /**
     * SPEC 456: the chat tab is the whole ERI Chat screen (model, thinking and Deep Search pickers, second opinion, attachments,
     * dictation, agent picker, side panel, artifacts). Null = the light tab of SPEC 403. [chatFull] is what the platform gives the
     * screen; the others are what the controller needs, as in ERI Chat.
     */
    val chatFull: io.github.enricof64.eri.chatui.ChatFullEnv? = null,
    /** The platform's microphone and pickers for the composer (attachments, dictation); null = none. */
    val chatTools: io.github.enricof64.eri.chatui.composer.ComposerTools? = null,
    /** Where the composer remembers each chat's model and reasoning choice; null with [chatFull] set = memory only. */
    val chatComposerPrefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs? = null,
    /** The phone's timer and location for the server's `device_action`; null = none. */
    val chatDeviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** Where focus mode and the list's agent filter are remembered; null = memory only. */
    val chatFocusStore: io.github.enricof64.eri.chatui.focus.FocusStore? = null,
    val chatAgentFilterStore: ((profileId: String) -> io.github.enricof64.eri.shared.history.AgentFilterStore)? = null,
    /** The microphone of the voice Diario entry (SPEC §472); null = no voice entry. */
    val journalRecorder: io.github.enricof64.eri.brainshell.sections.JournalRecorder? = null,
    /** The phone's notification centre for the Agenda reminders (SPEC §472); null = no such card in Settings. */
    val agendaReminderPlatform: io.github.enricof64.eri.brainshell.sections.AgendaReminderPlatform? = null,
    /** SPEC 681, 834: Progetti (projects and tickets of the work spaces), a section of «Altro». Null = the app has none. */
    val work: io.github.enricof64.eri.brainshell.work.WorkEnv? = null,
    /**
     * The pocket pack (SPEC 898): the copy of the person's own data kept on the phone, shown by Memorie, Contatti and Agenda when the
     * server cannot be reached, with a staleness banner and one status row in Settings. Null = off (the default): nothing is
     * downloaded, stored or shown, and the screens behave as before.
     */
    val offlinePack: io.github.enricof64.eri.brainshell.offline.OfflinePackHost? = null,
    /** Hands over to the phone's own contact editor for a person (the person page never edits names and numbers); null = none on this host. */
    val editContact: ((name: String) -> Unit)? = null,
)

/**
 * ERI Brain on iOS (SPEC §230): no profile = pairing; otherwise the tabs Oggi / ERI (the chat of :core:chatui) /
 * Impostazioni. Links arrive through [router] (`.onOpenURL` → [ShellRouter.onLink]).
 */
@Composable
fun BrainShell(env: BrainShellEnv, router: ShellRouter) {
    var theme by remember { mutableStateOf(ThemePrefs.read(env.prefs)) }
    BrainTheme(theme) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val state by router.state.collectAsState()
        val toast = rememberToaster()
        val linkInvalid = stringResource(Res.string.shell_link_invalid)
        LaunchedEffect(state.linkProblem) {
            state.linkProblem?.let { toast("$linkInvalid: $it"); router.linkProblemShown() }
        }
        val active = profiles.active
        // a profile that is gone takes its offline copy and queue with it
        val profileIds = profiles.profiles.map { it.id }
        LaunchedEffect(profileIds) { env.chatOfflineRetain?.invoke(profileIds) }
        // The assistant's name is per person (`/v1/me`): cached in the profile, refreshed when the profile changes, provided to every shared string.
        // back from the background: the name may have been changed on another device or on the web
        val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
        androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
        LaunchedEffect(active?.id, resumes.intValue) { active?.id?.let { env.repository.refreshAssistantName(it) } }
        val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, active?.assistantName, "ERI")
        androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
            if (active == null || state.addingProfile) {
                Pairing(env, router, firstProfile = active == null)
            } else {
                // a new profile = new controllers (the chat and the day belong to one server)
                key(active.id) { Main(env, router, active.id, active.displayName ?: active.name, active.initials, theme) { theme = it; ThemePrefs.write(env.prefs, it) } }
            }
        }
    }
}

@Composable
private fun Pairing(env: BrainShellEnv, router: ShellRouter, firstProfile: Boolean) {
    // the multiplatform `viewModel()` of Compose is not published for iOS under androidx.*: the shell owns these two for its lifetime
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    val state by router.state.collectAsState()
    val toast = rememberToaster()
    val qrInvalid = stringResource(Res.string.shell_qr_invalid)
    val cameraDenied = stringResource(Res.string.shell_qr_camera_denied)
    val scan = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> router.inviteFromQr(p.invite)
                is InviteParse.Invalid -> toast("$qrInvalid: ${p.reason}")
            }
            QrScanResult.CameraDenied -> toast(cameraDenied)
            QrScanResult.Cancelled -> Unit
        }
    }
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        OnboardingScreen(
            vm = vm,
            isFirstProfile = firstProfile,
            onDone = router::addProfileFinished,
            onBack = if (firstProfile) null else router::addProfileFinished,
            onScanQr = scan,
            invite = state.invite,
            confirmInvite = state.inviteFromLink,
            onInviteRejected = router::addProfileFinished,
            firstProfileTitle = stringResource(Res.string.shell_app_name),
            firstProfileSubtitle = stringResource(Res.string.shell_onboarding_subtitle),
            defaultServerUrl = "",
            oidcApp = "brain",
        )
    }
}

@Composable
private fun Main(env: BrainShellEnv, router: ShellRouter, profileId: String, displayName: String, initials: String, theme: ThemeMode, onTheme: (ThemeMode) -> Unit) {
    val state by router.state.collectAsState()
    val scope = rememberCoroutineScope()
    val chatBackend = remember { env.chatBackend(env.repository) }
    val voiceHost = remember(env) { env.voicePlatform?.let { VoiceHost(it, chatBackend::connect, env.hello, scope) } }
    DisposableEffect(voiceHost) { onDispose { voiceHost?.end() } }
    val offlineStores = remember(profileId) { env.chatOffline?.invoke(profileId) }
    val full = env.chatFull
    // one set per profile: the unread dots and the agent filter of one account never show on another
    val chatSeen = remember(profileId, env.chatSeen) { env.chatSeen?.invoke(profileId) }
    val chatAgentFilterStore = remember(profileId, env.chatAgentFilterStore) { env.chatAgentFilterStore?.invoke(profileId) }
    val chat = rememberChatHost(
        chatBackend, env.hello, voiceHost, approvalGate = env.approvalGate, offlineStores = offlineStores, seenStore = chatSeen,
        // SPEC 456: with the full screen, the composer has ERI Chat's controls (a null prefs would switch them all off)
        composerPrefs = env.chatComposerPrefs ?: if (full != null) io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs() else null,
        tools = env.chatTools, deviceTools = env.chatDeviceTools, focusStore = env.chatFocusStore, agentFilterStore = chatAgentFilterStore,
    )
    val voiceSession = voiceHost?.session?.collectAsState()?.value
    val voiceProblem = voiceHost?.problem?.collectAsState()?.value
    val micDenied = stringResource(Res.string.voice_mic_denied, assistantLabel())
    val toast = rememberToaster()
    LaunchedEffect(voiceProblem) { if (voiceProblem != null) { toast(micDenied); voiceHost?.problemShown() } }
    val today = remember { TodayController(env.todayBackend(env.repository), scope) }
    val account = remember(env) { AccountViewModel(env.accounts, env.offlinePack?.wrap(env.logoutHooks) ?: env.logoutHooks) }
    val offlinePack = env.offlinePack
    val backend = remember(env) { env.sections(env.repository).let { b -> if (offlinePack != null) io.github.enricof64.eri.brainshell.offline.OfflineSectionsBackend(b, offlinePack) else b } }
    // the copy is pulled on start (the first resume), when the profile changes and every time the app comes back to the front; a failure only shows in the status row
    LifecycleResumeEffect(offlinePack, profileId) {
        if (offlinePack != null) scope.launch { offlinePack.syncFor(profileId).refresh() }
        onPauseOrDispose { }
    }
    val sections = remember(backend) { SectionLoaders(backend, scope, env.today) }
    val unread by sections.unread.collectAsState()
    // SPEC §472: local notifications for the Agenda's events, planned again every time the app comes to the front (off until turned on in Settings)
    val agendaReminders = remember(backend, env.agendaReminderPlatform) { env.agendaReminderPlatform?.let { AgendaReminders(backend, it, env.prefs, env.today) } }
    LifecycleResumeEffect(agendaReminders) {
        scope.launch { agendaReminders?.refresh() }
        onPauseOrDispose { }
    }
    LaunchedEffect(env.devOpenMemory) { env.devOpenMemory?.let { id -> runCatching { sections.memoryActions.select(backend.memory(id)) } } }

    // one-shot requests of the router (a link, the brief) become calls on the chat controller
    LaunchedEffect(state.openConversation, state.newChat) {
        val id = state.openConversation
        when {
            id != null -> { chat.open(id); router.chatRequestHandled() }
            state.newChat -> { chat.newChat(); router.chatRequestHandled() }
        }
    }
    // the unread badge: on start and every time the app comes back to the foreground
    LifecycleResumeEffect(sections) {
        sections.refreshUnread()
        onPauseOrDispose { }
    }

    // the orb: ERI thinking while the chat answers, idle otherwise (the voice path drives its own orb in the chat tab)
    val chatState by chat.state.collectAsState()
    val orbMode = if (chatState.conversation.busy) OrbMode.THINKING else OrbMode.IDLE
    val visuals = rememberVoiceVisuals(orbMode, inputLevel = { 0f }, outputLevel = { 0f }, haptics = false)
    val tod = remember { TimeOfDay.now() }

    AccountDialogs(account, secondBrainPackage = null, logoutBody = stringResource(Res.string.shell_logout_body))
    Box(Modifier.fillMaxSize()) {
    WithTokenBanner(account) {
        // the keyboard owns the bottom of the screen while the person types: the bar goes away, the content keeps the whole height
        val imeVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
        // SPEC 834: Progetti (projects, tickets, their administration) is a section of «Altro», not a shell of its own.
        // Its chats and ERI Code sessions are the chat tab of this app.
        val workEnv = env.work
        val pendingWorkCode = remember { mutableStateOf<String?>(null) }
        // SPEC 681.11: «open this ERI Code session» asked by Progetti is applied when the chat tab's Code area has registered its hook
        LaunchedEffect(pendingWorkCode.value, state.tab) {
            val id = pendingWorkCode.value ?: return@LaunchedEffect
            if (state.tab != ShellTab.CHAT) return@LaunchedEffect
            var waited = 0
            while (chat.codeHook == null && waited < 3000) { kotlinx.coroutines.delay(50); waited += 50 }
            chat.codeHook?.invoke(id)
            pendingWorkCode.value = null
        }
        // SPEC 681.10: a work ticket / project from a link or a push opens Progetti, in its own space
        var workTicket by remember { mutableStateOf<io.github.enricof64.eri.brainshell.work.WorkTicketRequest?>(null) }
        var workProject by remember { mutableStateOf<io.github.enricof64.eri.brainshell.work.WorkProjectRequest?>(null) }
        val spaceUnavailable = stringResource(Res.string.shell_link_invalid)
        LaunchedEffect(state.workLink) {
            val link = state.workLink ?: return@LaunchedEffect
            router.workLinkHandled()
            val svc = workEnv?.services ?: return@LaunchedEffect          // no Progetti on this build: the link is spent
            val pid = svc.profiles.state.value.active?.id ?: return@LaunchedEffect
            val ok = io.github.enricof64.eri.brainshell.work.openWorkLink(svc, pid, link.spaceId)
            if (!ok) { toast(spaceUnavailable); return@LaunchedEffect }
            if (link.ticketId != null) workTicket = io.github.enricof64.eri.brainshell.work.WorkTicketRequest(link.ticketId, link.spaceId)
            else if (link.projectId != null) workProject = io.github.enricof64.eri.brainshell.work.WorkProjectRequest(link.projectId, link.spaceId)
            router.open(MoreSection.PROJECTS)
        }
        val projectsOffered = workEnv != null && io.github.enricof64.eri.shared.spaces.ProjectsAccess.available(
            io.github.enricof64.eri.brainshell.spaces.rememberSpaces(workEnv.services),
        )
        val bridge = remember(chat, router) {
            object : io.github.enricof64.eri.brainshell.work.WorkChatBridge {
                override fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean {
                    if (projectId == null) { router.select(ShellTab.CHAT); chat.newChat(); return true }
                    scope.launch {
                        // the project's chat folder the list already holds: the plain-folder path, no spaces round trip
                        val known = chat.history.state.value.projects.firstOrNull { it.brainProjectId == projectId }
                        val err = if (known != null) chat.startChatInFolder(spaceId, known, private = visibility == "private")
                        else {
                            val name = try { env.repository.spacesApi().projects(spaceId).firstOrNull { it.id == projectId }?.name } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { null }.orEmpty()
                            chat.startWorkChat(spaceId, io.github.enricof64.eri.shared.spaces.SpaceProject(id = projectId, name = name), private = visibility == "private")
                        }
                        if (err != null) { toast(err); return@launch }
                        draft?.takeIf { it.isNotBlank() }?.let { chat.conv.setDraft(it) }
                        router.select(ShellTab.CHAT)
                    }
                    return true
                }

                override fun openChat(conversationId: String, spaceId: String?): Boolean {
                    if (spaceId != null) chat.openInSpace(conversationId, spaceId) else chat.open(conversationId)
                    router.select(ShellTab.CHAT)
                    return true
                }

                // a session: the chat tab's Code area opens it (its `codeHook`); the project's own Code page waits for the chat's ERI Code rework
                override fun openCode(spaceId: String, projectId: String, sessionId: String?): Boolean {
                    if (sessionId.isNullOrBlank()) return false
                    pendingWorkCode.value = sessionId; router.select(ShellTab.CHAT)
                    return true
                }
            }
        }
        val projectsEnv = remember(workEnv, bridge) {
            workEnv?.let {
                io.github.enricof64.eri.brainshell.work.WorkEnv(
                    it.services, io.github.enricof64.eri.brainshell.work.BridgedWorkHost(it.host, bridge),
                    it.devTab, it.devTicket, it.devProject, it.devChat, it.devProfile,
                )
            }
        }
        LaunchedEffect(bridge) {
            // DEBUG SEAM (`-eriDevWorkChat`): the same call a tap on «New chat» makes
            workEnv?.devChat?.split(':', limit = 3)?.takeIf { it.size == 3 }?.let { (pr, vis, text) -> bridge.newChat(io.github.enricof64.eri.brainshell.work.WorkFixture.WS, pr, vis, text) }
        }
        val sectionContent: @Composable (AppSection, Modifier) -> Unit = { section, modifier ->
            Box(modifier) {
                when (section) {
                    AppSection.CALENDARIO -> AgendaScreen(sections.agenda)
                    AppSection.MEMORIE -> MemoriesScreen(sections.memoryActions, imePadding = true)
                    else -> SectionContent(section, SectionScreens(
                        notifications = { NotificationsScreen(
                            sections.notifications,
                            onOpenLink = { _, link -> router.onLink(link); true },
                            refreshOnOpen = true,
                        ) },
                        journal = { JournalScreen(sections.journal, recorder = env.journalRecorder, todayIso = sections.todayIso) },
                        news = {
                            val uri = LocalUriHandler.current
                            // only an http(s) address is opened (an iOS device has no other app to hand a javascript: or a file: link to)
                            val news = remember(backend, profileId) {
                                NewsController(
                                    NewsFeedRepository(SectionsNewsRemote(backend) { profileId }, StorageNewsKv(env.prefs)), scope,
                                    NewsHooks(openUrl = { url -> if (NewsView.isWebUrl(url)) runCatching { uri.openUri(url) } }),
                                )
                            }
                            NewsScreen(
                                news,
                                image = { id, wide -> NewsImages.load(backend, profileId, id, wide) },
                                onOpenEdition = { id -> router.onLink(if (id != null) "brain://chat/$id" else "brain://news") },
                                refreshOnOpen = true,
                            )
                        },
                        health = { HealthScreen(sections.health) },
                        projects = {
                            projectsEnv?.let {
                                io.github.enricof64.eri.brainshell.work.ProjectsScreen(
                                    it, workTicket, workProject,
                                    screens = io.github.enricof64.eri.brainshell.work.sharedWorkScreens(it.services, env.today, env.journalRecorder),
                                )
                            }
                        },
                        finance = {
                            // SPEC §906: the new Finance screens when the server offers them, the classic overview otherwise
                            io.github.enricof64.eri.brainshell.finance.FinanceEntry(
                                repository = env.repository, profileKey = profileId,
                                onAsk = { router.onLink("brain://eri") },
                                classic = { FinanceScreen(sections.finance) },
                            )
                        },
                        contacts = {
                            // the person page (relations, timeline, commitments...): one door to the server, the language of the summary, the phone's editor
                            val people = remember(profileId) {
                                io.github.enricof64.eri.phone.people.PersonPageHost(
                                    io.github.enricof64.eri.shared.net.LazyPeopleTransport { env.repository.people() },
                                    cache = null, lang = env.hello().lang, editContact = env.editContact,
                                )
                            }
                            ContactsScreen(sections.contacts, people = people)
                        },
                        wiki = { WikiScreen(sections.wiki) },
                        graph = { GraphScreen(sections.graph) },
                        calls = { CallsScreen(sections.calls, onOpenContact = { id, name -> SectionNav.openContact(id, name); router.open(MoreSection.CONTACTS) }) },
                        files = {
                            // SPEC §999.5: the filing assistant's cards and weekly session, a row in Documenti that draws nothing while the filer is off
                            val filing = remember(profileId) { io.github.enricof64.eri.brainshell.sections.FilingController(io.github.enricof64.eri.brainshell.sections.ApiFilingBackend { env.repository.filing() }, scope) }
                            LaunchedEffect(filing) { filing.load() }
                            FilesScreen(sections.files, me = env.repository.profiles.state.collectAsState().value.active?.userId,
                                extra = { io.github.enricof64.eri.brainshell.sections.FilingPanel(filing) })
                        },
                        system = { SystemScreen(sections.system, env.appVersion, LocalUriHandler.current::openUri) },
                    ), Modifier.fillMaxSize())
                }
            }
        }
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            // SPEC 622: the frame of Android's shell (bar, rail on an iPad, back row, transitions) with iOS' slots
            ShellFrame(
                nav = ShellMap.toFrame(state),
                onNav = router::frameMoved,
                initials = initials.take(2).ifBlank { "?" },
                unread = unread,
                visuals = visuals,
                tod = tod,
                onProfileClick = { router.open(MoreSection.SETTINGS) },
                // tap = ERI; hold (450 ms) = the voice conversation, in the app (iOS has no side-key assistant)
                onTalk = { if (voiceHost != null) voiceHost.start(null) else router.select(ShellTab.CHAT) },
                barVisible = !imeVisible,
                platformInsets = true,
                topBarStart = 4.dp,
                topBarEnd = 0.dp,
                contentOverride = if (state.sub == MoreSection.SETTINGS) {
                    { modifier ->
                        Column(modifier) {
                            ShellBackRow(onBack = router::back)
                            Box(Modifier.weight(1f)) { Settings(env, router, account, theme, onTheme, backend, agendaReminders, profileId) }
                        }
                    }
                } else null,
                slots = ShellSlots(
                    today = { modifier, topBar ->
                        TodayScreen(today, displayName, onOpenConversation = router::openConversation, modifier = modifier, onOpenChat = { router.onLink("brain://eri") },
                            unread = unread, onOpenNotifications = { router.open(MoreSection.NOTIFICATIONS) }, onOpenJournal = { router.open(MoreSection.JOURNAL) },
                            topBar = topBar ?: {})
                    },
                    eri = { modifier -> Box(modifier) { if (full != null) ChatFull(chat, chatBackend, env.repository, env.hello, full) else ChatRoot(chat) } },
                    section = sectionContent,
                    more = { _ -> MoreScreen(unread, showProjects = projectsOffered) { router.open(it) } },
                ),
            )
            // the voice conversation covers everything (bar included) until it is ended
            if (voiceSession != null && voiceHost != null) VoiceOverlay(voiceSession, onEnd = voiceHost::end)
        }
    }
        offlinePack?.let { io.github.enricof64.eri.brainshell.offline.OfflineBanner(it, Modifier.align(Alignment.TopCenter)) }
    }
}

@Composable
private fun Settings(env: BrainShellEnv, router: ShellRouter, account: AccountViewModel, theme: ThemeMode, onTheme: (ThemeMode) -> Unit, backend: SectionsBackend, agendaReminders: AgendaReminders?, profileId: String) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
            .verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.lg),
    ) {
        Text(stringResource(Res.string.shell_settings_title), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.padding(bottom = Space.lg))
        AccountSection(account, online = true)
        Spacer(Modifier.height(Space.md))
        ThemeCard(theme, onTheme)
        Spacer(Modifier.height(Space.md))
        if (agendaReminders != null) {
            AgendaRemindersCard(agendaReminders)
            Spacer(Modifier.height(Space.md))
        }
        env.offlinePack?.let { host ->
            io.github.enricof64.eri.brainshell.offline.OfflinePackStatusCard(host, profileId)
            Spacer(Modifier.height(Space.md))
        }
        SettingsWebCard(backend)
        Spacer(Modifier.height(Space.md))
        OutlinedButton(onClick = router::startAddProfile, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(Res.string.shell_add_profile))
        }
        Spacer(Modifier.height(Space.xl))
        Overline(stringResource(Res.string.shell_about_title))
        Spacer(Modifier.height(Space.xs))
        Text(stringResource(Res.string.shell_about_version, env.appVersion), style = BrainType.bodySmall, color = c.t3)
    }
}

/** Theme (system, light, dark): Android's `BrainThemePicker`, as a card with the same segmented control. */
@Composable
private fun ThemeCard(theme: ThemeMode, onTheme: (ThemeMode) -> Unit) {
    val c = BrainTheme.colors
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Icon(Icons.Rounded.Contrast, null, tint = c.t2, modifier = Modifier.size(28.dp))
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.shell_theme_title), style = BrainType.cardTitle, color = c.t1)
                Text(stringResource(Res.string.shell_theme_blurb), style = BrainType.bodySmall, color = c.t2)
            }
        }
        Spacer(Modifier.height(12.dp))
        BrainSegmented(stringArrayResource(Res.array.shell_theme_options), theme.ordinal, { onTheme(ThemeMode.entries[it]) })
    }
}

/** The theme choice, kept in [KeyValueStorage] as the enum's name. */
object ThemePrefs {
    private const val KEY = "brain.theme"
    fun read(store: KeyValueStorage?): ThemeMode = store?.getString(KEY)?.let { n -> ThemeMode.entries.firstOrNull { it.name == n } } ?: ThemeMode.SYSTEM
    fun write(store: KeyValueStorage?, mode: ThemeMode) { store?.putString(KEY, mode.name) }
}
