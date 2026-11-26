package io.github.enricof64.eri.brainshell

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
import io.github.enricof64.eri.brainshell.nav.SHELL_NAV_BAR_HEIGHT
import io.github.enricof64.eri.brainshell.nav.SectionContent
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.nav.SectionScreens
import io.github.enricof64.eri.brainshell.nav.ShellBackRow
import io.github.enricof64.eri.brainshell.nav.ShellTopBar
import io.github.enricof64.eri.brainshell.voice.VoiceHost
import io.github.enricof64.eri.brainshell.voice.VoiceOverlay
import io.github.enricof64.eri.brainshell.voice.VoicePlatform
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.rememberChatController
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
    val chatSeen: io.github.enricof64.eri.chatui.ChatSeenStore? = null,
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
    val chatAgentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore? = null,
    /** The microphone of the voice Diario entry (SPEC §472); null = no voice entry. */
    val journalRecorder: io.github.enricof64.eri.brainshell.sections.JournalRecorder? = null,
    /** The phone's notification centre for the Agenda reminders (SPEC §472); null = no such card in Settings. */
    val agendaReminderPlatform: io.github.enricof64.eri.brainshell.sections.AgendaReminderPlatform? = null,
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
        if (active == null || state.addingProfile) {
            Pairing(env, router, firstProfile = active == null)
        } else {
            // a new profile = new controllers (the chat and the day belong to one server)
            key(active.id) { Main(env, router, active.id, active.displayName ?: active.name, active.initials, theme) { theme = it; ThemePrefs.write(env.prefs, it) } }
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
    val chat = rememberChatController(
        chatBackend, env.hello, voiceHost, approvalGate = env.approvalGate, offlineStores = offlineStores, seenStore = env.chatSeen,
        // SPEC 456: with the full screen, the composer has ERI Chat's controls (a null prefs would switch them all off)
        composerPrefs = env.chatComposerPrefs ?: if (full != null) io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs() else null,
        tools = env.chatTools, deviceTools = env.chatDeviceTools, focusStore = env.chatFocusStore, agentFilterStore = env.chatAgentFilterStore,
    )
    val voiceSession = voiceHost?.session?.collectAsState()?.value
    val voiceProblem = voiceHost?.problem?.collectAsState()?.value
    val micDenied = stringResource(Res.string.voice_mic_denied)
    val toast = rememberToaster()
    LaunchedEffect(voiceProblem) { if (voiceProblem != null) { toast(micDenied); voiceHost?.problemShown() } }
    val today = remember { TodayController(env.todayBackend(env.repository), scope) }
    val account = remember(env) { AccountViewModel(env.accounts, env.logoutHooks) }
    val backend = remember(env) { env.sections(env.repository) }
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
    WithTokenBanner(account) {
        val bottomOnly = WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom)
        val inset = with(LocalDensity.current) { WindowInsets.safeDrawing.getBottom(this).toDp() }
        // the keyboard owns the bottom of the screen while the person types in the chat
        val imeVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            // With the bar shown, the bottom insets (home indicator) are the bar's: consumed, so the content does not pad twice.
            // With the keyboard up the bar is gone and NOTHING is consumed: the chat's own safeDrawing padding then lifts the
            // composer above the keyboard (consuming the IME here left the composer under it).
            Box(Modifier.fillMaxSize().padding(bottom = if (imeVisible) 0.dp else SHELL_NAV_BAR_HEIGHT + inset).consumeWindowInsets(if (imeVisible) WindowInsets(0) else bottomOnly)) {
                val top = Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
                val sub = state.sub
                when {
                    sub != null -> Column(top.fillMaxSize()) {
                        ShellBackRow(onBack = router::back)
                        Box(Modifier.weight(1f)) {
                            val section = sub.appSection()
                            if (section == null) Settings(env, router, account, theme, onTheme, backend, agendaReminders)
                            else SectionContent(section, SectionScreens(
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
                                finance = { FinanceScreen(sections.finance) },
                                contacts = { ContactsScreen(sections.contacts) },
                                wiki = { WikiScreen(sections.wiki) },
                                graph = { GraphScreen(sections.graph) },
                                calls = { CallsScreen(sections.calls, onOpenContact = { id, name -> SectionNav.openContact(id, name); router.open(MoreSection.CONTACTS) }) },
                                files = { FilesScreen(sections.files, me = env.repository.profiles.state.collectAsState().value.active?.userId) },
                                system = { SystemScreen(sections.system, env.appVersion, LocalUriHandler.current::openUri) },
                            ), Modifier.fillMaxSize())
                        }
                    }
                    state.tab == ShellTab.TODAY -> Box(top) {
                        TodayScreen(today, displayName, onOpenConversation = router::openConversation, onOpenChat = { router.onLink("brain://eri") },
                            unread = unread, onOpenNotifications = { router.open(MoreSection.NOTIFICATIONS) }, onOpenJournal = { router.open(MoreSection.JOURNAL) }, topBar = {
                            ShellTopBar(initials.take(2).ifBlank { "?" }, unread, visuals, tod, onProfileClick = { router.open(MoreSection.SETTINGS) },
                                onInbox = { router.open(MoreSection.NOTIFICATIONS) }, start = 4.dp, end = 0.dp)
                        })
                    }
                    state.tab == ShellTab.AGENDA -> Box(top) { AgendaScreen(sections.agenda) }
                    state.tab == ShellTab.CHAT -> if (full != null) ChatFull(chat, chatBackend, env.repository, env.hello, full) else ChatRoot(chat)
                    state.tab == ShellTab.MEMORIES -> Box(top) { MemoriesScreen(sections.memoryActions, imePadding = true) }
                    else -> Box(top) { MoreScreen(unread) { router.open(it) } }
                }
            }
            if (!imeVisible) {
                BrainNavBar(
                    left = listOf(
                        NavSlot(stringResource(Res.string.shell_tab_today), Icons.Outlined.WbSunny, Icons.Rounded.WbSunny),
                        NavSlot(stringResource(Res.string.shell_tab_agenda), Icons.Outlined.CalendarMonth, Icons.Rounded.CalendarMonth),
                    ),
                    right = listOf(
                        NavSlot(stringResource(Res.string.shell_tab_memories), Icons.Outlined.Psychology, Icons.Rounded.Psychology),
                        // the notification inbox sits under «Altro»: the unread badge goes here
                        NavSlot(stringResource(Res.string.shell_tab_more), Icons.Outlined.GridView, Icons.Rounded.GridView, badge = unread),
                    ),
                    selected = when (state.tab) {
                        ShellTab.TODAY -> 0; ShellTab.AGENDA -> 1; ShellTab.MEMORIES -> 2; ShellTab.MORE -> 3; ShellTab.CHAT -> null
                    },
                    onSelect = { i -> router.select(listOf(ShellTab.TODAY, ShellTab.AGENDA, ShellTab.MEMORIES, ShellTab.MORE)[i]) },
                    centerLabel = stringResource(Res.string.shell_tab_chat),
                    centerSelected = state.tab == ShellTab.CHAT,
                    bottomInset = inset,
                    modifier = Modifier.align(Alignment.BottomCenter),
                ) {
                    // tap = ERI; hold (450 ms) = the voice conversation, in the app (iOS has no side-key assistant)
                    NavOrb(visuals, onTap = { router.select(ShellTab.CHAT) }, onLongPress = { if (voiceHost != null) voiceHost.start(null) else router.select(ShellTab.CHAT) }, size = 84, bias = tod.bias, description = "ERI")
                }
            }
            // the voice conversation covers everything (bar included) until it is ended
            if (voiceSession != null && voiceHost != null) VoiceOverlay(voiceSession, onEnd = voiceHost::end)
        }
    }
}

@Composable
private fun Settings(env: BrainShellEnv, router: ShellRouter, account: AccountViewModel, theme: ThemeMode, onTheme: (ThemeMode) -> Unit, backend: SectionsBackend, agendaReminders: AgendaReminders?) {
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
