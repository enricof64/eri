// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatFull
import io.github.enricof64.eri.chatui.ChatFullEnv
import io.github.enricof64.eri.chatui.ChatListFilter
import io.github.enricof64.eri.chatui.ChatRoot
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.panel.ChatPanel
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.panel.PanelRegistry
import io.github.enricof64.eri.chatui.rememberChatHost
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.PhoneColumnMaxWidth
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.padding
import io.github.enricof64.eri.chatui.resources.chat_app_name
import io.github.enricof64.eri.chatui.resources.chat_voice_denied
import io.github.enricof64.eri.chatui.resources.sources_unavailable
import io.github.enricof64.eri.chatui.resources.chat_onboarding_subtitle
import io.github.enricof64.eri.core.onboarding.generated.resources.account_qr_camera_denied
import io.github.enricof64.eri.core.onboarding.generated.resources.account_qr_invalid
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.resolveString
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.Res as ChatRes
import io.github.enricof64.eri.core.onboarding.generated.resources.Res as OnbRes
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screen. */
class ChatAppEnv(
    val repository: BrainRepository,
    val hello: () -> ClientMessage.Hello,
    /** The iOS voice path (another module); null = no microphone button. */
    val voice: ChatVoiceHost? = null,
    /** Where the composer remembers each chat's model and reasoning choice (the device's storage); null = a memory-only one. */
    val composerPrefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs? = null,
    /** Where the list remembers when each chat was last seen, for the «unread» dots (the device's storage); null = memory only. */
    val seenStore: ((profileId: String) -> io.github.enricof64.eri.chatui.ChatSeenStore)? = null,
    /** SPEC §432: the agent filter of the chat list, kept on the device; null = memory only. */
    val agentFilterStore: ((profileId: String) -> io.github.enricof64.eri.shared.history.AgentFilterStore)? = null,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** DEBUG SEAM: use the scripted [FixtureChatBackend] instead of a server. */
    val devFixture: Boolean = false,
    /** DEBUG SEAM: open this chat when the UI starts. */
    val devOpenChat: String? = null,
    /** DEBUG SEAM: start a new chat and send this text when the UI starts. */
    val devAutoSend: String? = null,
    /** DEBUG SEAM: open an empty new chat when the UI starts. */
    val devNewChat: Boolean = false,
    /** DEBUG SEAM: the state the fixture's email card starts in (`draft`, `sending`, `sent`). */
    val devMailState: String? = null,
    /** DEBUG SEAM: type this in the list's search field when the UI starts. */
    val devSearch: String? = null,
    /** DEBUG SEAM: on the onboarding screen, try to connect to this server with a made-up token (shows the error path). */
    val devConnect: String? = null,
    /** The platform's microphone (and pickers) for the composer; null = none. */
    val tools: io.github.enricof64.eri.chatui.composer.ComposerTools? = null,
    /** DEBUG SEAM: start a dictation at launch (`recording` stays recording, `done` also stops it). */
    val devDictate: String? = null,
    /** DEBUG SEAM: run this pick (`photos`, `camera`, `files`) at launch. */
    val devPick: String? = null,
    /** DEBUG SEAM: the list's filter segment at start (`all`, `chat`, `voice`, `code`). */
    val devFilter: String? = null,
    /** DEBUG SEAM: open this side-panel area at start (`projects`, `agents`, ...). */
    val devPanel: String? = null,
    /**
     * More side-panel areas (ERI Code, the Artifacts viewer): each replaces the placeholder of the same id
     * (`PanelRegistry.CODE`, `PanelRegistry.ARTIFACTS`).
     */
    val panelAreas: List<PanelArea> = emptyList(),
    /** The platform's sandboxed web view and share sheet for artifacts (SPEC §18); null = no artifact UI (the tile stays a placeholder). */
    val artifactPlatform: io.github.enricof64.eri.chatui.artifacts.ArtifactPlatform? = null,
    /** DEBUG SEAM: open this artifact in the viewer at start (`id` or `id:version`). */
    val devArtifact: String? = null,
    /** DEBUG SEAM: the viewer's mode at start (`code` or `preview`). */
    val devArtifactMode: String? = null,
    /** DEBUG SEAM: open this ERI Code session in the Code area at start (`fx-code-1` in the fixture). */
    val devCodeSession: String? = null,
    /** DEBUG SEAM: select this tab of the open Code session (`changes`, `files`). */
    val devCodeTab: String? = null,
    /** DEBUG SEAM: open the «New session» page of the Code area at start. */
    val devCodeNew: Boolean = false,
    /** The device-owner check before an ERI Code approval (Face ID, Touch ID or the passcode); null = «Approve» is not offered here. */
    val approvalGate: io.github.enricof64.eri.chatui.code.ApprovalGate? = null,
    /** Change token, sign out, switch profile (the account card of Settings); null = Settings without an account card. */
    val accounts: io.github.enricof64.eri.shared.profile.AccountManager? = null,
    /** DEBUG SEAM: open this page of the list menu at start (`settings`, `archived`, `trash`). */
    val devPage: String? = null,
    /** The offline copy and the queue of waiting messages, per profile (SPEC §392); null = none. */
    val offline: ((profileId: String) -> io.github.enricof64.eri.chatui.offline.OfflineStores)? = null,
    /** Drops the offline data of profiles that no longer exist. */
    val offlineRetain: ((profileIds: Collection<String>) -> Unit)? = null,
    /** Keeps a secret card out of the app switcher and screen recordings (SPEC §838); null = none. */
    val secureScreen: io.github.enricof64.eri.chatui.secretcard.SecureScreen? = null,
    /** Where the agent gallery's «Resume the last chat» is kept, per profile; null = remembered while the screen lives. */
    val galleryResume: ((profileId: String) -> io.github.enricof64.eri.chatui.panel.GalleryResumePrefs)? = null,
    /** The agents' autonomy flags (Crew tile, roster) kept on the device, per profile; null = none kept. */
    val autonomyCache: ((profileId: String) -> io.github.enricof64.eri.chat.data.AutonomyCache)? = null,
    /** DEBUG SEAM (with the fixture): the fixture server is unreachable, as in airplane mode. */
    val devAirplane: Boolean = false,
    /** DEBUG SEAM: the fixture server answers again this many seconds after launch. */
    val devAirplaneBackAfter: Int? = null,
    /** The phone's timer (a local notification) and location for the server's `device_action` (SPEC §400); null = none declared. */
    val deviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** PDFKit's page drawing for a cited document's original PDF (SPEC §156, §400); null = no «Open the PDF» button. */
    val pdf: io.github.enricof64.eri.chatui.sources.PdfPlatform? = null,
    /** DEBUG SEAM: run this device tool at start (`timer`, `location`) and print its answer on screen. */
    val devPhone: String? = null,
    /** DEBUG SEAM: open the fixture's cited document (`doc`) and then its PDF (`pdf`) at start. */
    val devSource: String? = null,
    /** DEBUG SEAM: post this prompt to the App Intents' inbox at start, as `Ask ERI` would (`-` = an empty new chat). */
    val devIntent: String? = null,
    /** Where focus mode is remembered (the device's storage); null = memory only. */
    val focusStore: io.github.enricof64.eri.chatui.focus.FocusStore? = null,
    /** DEBUG SEAM: open the work-chat sheet at start (`chat` = on the first project's «shared or private» question, `project` = «New project»). */
    val devWorkDialog: String? = null,
    /** DEBUG SEAM: start in focus mode (`YES`) or out of it (`NO`). */
    val devFocus: Boolean? = null,
    /** DEBUG SEAM: with the fixture, start the chat in image mode (`on`) with the paid model picked (`pick`), SPEC §712. */
    val devImageMode: String? = null,
    /** DEBUG SEAM: press the microphone button at start (the fixture plays a scripted spoken turn), SPEC 725. */
    val devVoice: Boolean = false,
    /** SPEC §470: the oldest share the share extension left for ERI Chat (its files already copied to the app's own temp folder); [SharedChat.done] removes it from the inbox. Null = no extension. */
    val shareNext: (() -> SharedChat?)? = null,
)

/** A message shared from another app: what ERI Chat sends, as a new chat (the same as Android's sheet «Chiedi a ERI»). */
class SharedChat(val text: String, val files: List<io.github.enricof64.eri.chat.data.PendingAttachment>, val done: () -> Unit = {})

/** ERI Chat on iOS: the shared chat screen (:core:chatui) on the active profile. */
@Composable
fun ChatApp(env: ChatAppEnv) {
    // The assistant's name is per person (`/v1/me`): cached in the profile, refreshed when the profile changes, provided to every shared string.
    val nameProfiles by env.repository.profiles.state.collectAsState()
    val nameActive = nameProfiles.active
    // back from the background: the name may have been changed on another device or on the web
    val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
    LaunchedEffect(nameActive?.id, resumes.intValue) { nameActive?.id?.let { env.repository.refreshAssistantName(it) } }
    val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, nameActive?.assistantName, "ERI")
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
    BrainTheme(ThemeMode.SYSTEM, maxContentWidth = PhoneColumnMaxWidth) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        // a profile that is gone takes its offline copy and queue with it (never in a fixture run: it has no profile)
        val profileIds = profiles.profiles.map { it.id }
        LaunchedEffect(profileIds) { if (!env.devFixture) env.offlineRetain?.invoke(profileIds) }
        val airplane = remember(env.devAirplane, env.devAirplaneBackAfter) {
            io.github.enricof64.eri.chatui.offline.Airplane(on = env.devFixture && env.devAirplane)
        }
        LaunchedEffect(airplane, env.devAirplaneBackAfter) {
            env.devAirplaneBackAfter?.let { kotlinx.coroutines.delay(it * 1000L); airplane.on.value = false }
        }
        val backend: ChatBackend? = remember(active?.id, env.devFixture, env.devMailState, airplane) {
            when {
                env.devFixture -> FixtureChatBackend(mailState = env.devMailState ?: "draft", filters = true, spacesReachable = { !airplane.on.value })
                    .let { if (env.devAirplane) io.github.enricof64.eri.chatui.offline.AirplaneBackend(it, airplane.on) else it }
                active != null -> RepositoryChatBackend(env.repository, filters = true)
                else -> null
            }
        }
        if (backend == null) {
            Pairing(env.repository, env.devConnect)
            return@BrainTheme
        }
        val offlineStores = remember(active?.id, env.devFixture) {
            env.offline?.invoke(if (env.devFixture) "fixture" else active?.id ?: return@remember null)
        }
        // one set per profile: the unread dots and the agent filter of one account never show on another (the stores write on creation)
        val seen = remember(active?.id, env.devFixture) { if (env.devFixture) null else active?.id?.let { id -> env.seenStore?.invoke(id) } }
        val agentFilter = remember(active?.id, env.devFixture) { if (env.devFixture) null else active?.id?.let { id -> env.agentFilterStore?.invoke(id) } }
        val controller = rememberChatHost(
            backend, env.hello, env.voice, tools = env.tools, approvalGate = env.approvalGate, offlineStores = offlineStores,
            // the fixture's recent chats start unread so a screenshot shows the dots
            focusStore = env.focusStore,
            agentFilterStore = if (env.devFixture) null else agentFilter,
            seenStore = if (env.devFixture) io.github.enricof64.eri.chatui.MemoryChatSeenStore(baseline = kotlin.time.Clock.System.now().epochSeconds - 3500.0) else seen,
            composerPrefs = if (env.devFixture) io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs()
                else env.composerPrefs ?: io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs(),
            deviceTools = env.deviceTools,
        )
        // SPEC §400: «Ask ERI …» from Siri, Spotlight or Shortcuts: a new chat, the question sent as its first message
        val launchRequest by io.github.enricof64.eri.chatui.shortcuts.ChatLaunchInbox.pending.collectAsState()
        LaunchedEffect(controller, launchRequest) {
            if (launchRequest == null) return@LaunchedEffect
            val r = io.github.enricof64.eri.chatui.shortcuts.ChatLaunchInbox.take() ?: return@LaunchedEffect
            val projectId = r.projectId
            if (projectId != null) { controller.requestProject(projectId); return@LaunchedEffect }
            controller.newChat()
            if (r.voice) controller.voice?.start(null)
            if (r.text.isNotBlank()) controller.send(r.text)
        }
        // SPEC §460: a tapped push notification (APNs) opens its conversation; the Swift delegate leaves the link in PushLinkInbox
        val pushLink by io.github.enricof64.eri.shared.push.PushLinkInbox.pending.collectAsState()
        LaunchedEffect(controller, pushLink) {
            if (pushLink == null) return@LaunchedEffect
            val link = io.github.enricof64.eri.shared.push.PushLinkInbox.take(kotlin.time.Clock.System.now().toEpochMilliseconds()) ?: return@LaunchedEffect
            // SPEC §832: an invitation (or a shared-folder link) opens the Projects area, not a conversation
            val route = io.github.enricof64.eri.shared.nav.BrainRoute.parse(link)
            if (route is io.github.enricof64.eri.shared.nav.BrainRoute.Projects) controller.requestProjects(route.folderId, route.invites)
            else io.github.enricof64.eri.shared.nav.ChatLink.conversationId(link)?.let { controller.open(it) }
        }
        // SPEC §470: shares from other apps wait in the App Group inbox; each one becomes a new chat, sent at once (Android's sheet does too)
        // The inbox is the queue (core ShareDelivery): a share leaves it only when the chat took it. A share that could not start a turn sits in the
        // composer, unsent, and nothing else is opened until that chat has sent a turn or the person left it (a new chat would wipe it).
        val shares = remember(controller) {
            io.github.enricof64.eri.chatui.ShareDelivery<SharedChat>({ env.shareNext?.invoke() }, { it.done() })
        }
        val takeShares = {
            shares.pump(
                open = { r ->
                    controller.newChat()
                    if (r.files.isNotEmpty()) controller.addAttachments(r.files)
                    controller.send(r.text)
                },
                choicePending = { controller.modelChoice.value.confirm != null },
                // also while the paid-model question holds the text: dismissing it would drop it (the draft is emptied when the turn is sent)
                settle = { r, _ -> controller.conv.setDraft(r.text) },
            )
            Unit
        }
        LaunchedEffect(controller) { takeShares() }
        androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { takeShares() }
        // the share's chat sent its turn, or the person went back to the list: the shares that waited go on
        val screen by controller.state.collectAsState()
        val shareChatDone = !screen.open || screen.conversation.messages.isNotEmpty()
        LaunchedEffect(controller, shareChatDone) { if (shareChatDone && shares.blocked) { shares.unblock(); takeShares() } }
        LaunchedEffect(env.devIntent) {
            env.devIntent?.let { io.github.enricof64.eri.chatui.shortcuts.ChatLaunchInbox.post(io.github.enricof64.eri.chatui.shortcuts.LaunchRequest(it.takeIf { t -> t != "-" }.orEmpty())) }
        }
        LaunchedEffect(controller) {
            env.devFocus?.let { controller.focus?.set(it) }
            controller.spaces?.devStart = when (env.devWorkDialog) {
                "chat" -> io.github.enricof64.eri.chatui.spaces.StartDialog.CHAT
                "project" -> io.github.enricof64.eri.chatui.spaces.StartDialog.PROJECT
                else -> null
            }
            env.devFilter?.let { f -> ChatListFilter.entries.firstOrNull { it.name.equals(f, true) }?.let(controller::setFilter) }
            when {
                env.devAutoSend != null -> { controller.newChat(); controller.send(env.devAutoSend) }
                env.devOpenChat != null -> controller.open(env.devOpenChat)
                env.devNewChat -> controller.newChat()
                env.devSearch != null -> controller.search(env.devSearch)
            }
        }
        LaunchedEffect(controller, env.devVoice) {
            if (!env.devVoice) return@LaunchedEffect
            kotlinx.coroutines.delay(2500)
            controller.startVoice()
        }
        LaunchedEffect(controller, env.devImageMode) {
            val mode = env.devImageMode ?: return@LaunchedEffect
            kotlinx.coroutines.delay(2500)
            controller.conv.setImageMode(true)
            if (mode == "pick") controller.conv.selectImageModel("img-quality")
        }
        LaunchedEffect(controller, env.devDictate) {
            val mode = env.devDictate ?: return@LaunchedEffect
            kotlinx.coroutines.delay(1500)
            controller.dictation?.toggle()
            if (mode == "done") { kotlinx.coroutines.delay(1200); controller.dictation?.toggle() }
        }
        LaunchedEffect(controller, env.devPick) {
            val kind = when (env.devPick) {
                "photos" -> io.github.enricof64.eri.chatui.composer.PickKind.PHOTOS
                "camera" -> io.github.enricof64.eri.chatui.composer.PickKind.CAMERA
                "files" -> io.github.enricof64.eri.chatui.composer.PickKind.FILES
                else -> return@LaunchedEffect
            }
            kotlinx.coroutines.delay(1500)
            controller.pick(kind)
        }
        ChatFull(controller, backend, env.repository, env.hello, ChatFullEnv(
            approvalGate = env.approvalGate, artifactPlatform = env.artifactPlatform, pdf = env.pdf, deviceTools = env.deviceTools,
            panelAreas = env.panelAreas, account = env.accounts?.let { m -> { ChatAccountCard(m) } }, fixture = env.devFixture,
            devPanel = env.devPanel, devArtifact = env.devArtifact, devArtifactMode = env.devArtifactMode, devCodeSession = env.devCodeSession,
            devCodeTab = env.devCodeTab, devCodeNew = env.devCodeNew, devPage = env.devPage, devSource = env.devSource, devPhone = env.devPhone,
            autonomyCache = env.autonomyCache, secureScreen = env.secureScreen, galleryResume = env.galleryResume,
        ))
        val voice = env.voice
        if (voice != null) {
            val session by voice.session.collectAsState()
            val denied by voice.denied.collectAsState()
            session?.let { s -> ChatVoiceOverlay(s, onEnd = { voice.end(); controller.refreshList() }, route = voice.route) }
            if (denied) VoiceDenied(onDismiss = voice::dismissDenied)
        }
    }
    }
}

/** No profile yet: the same onboarding as ERI Chat on Android (QR, token, server sign-in). */
@Composable
private fun Pairing(repository: BrainRepository, devConnect: String?) {
    val vm = remember(repository) { OnboardingViewModel(repository) }
    LaunchedEffect(devConnect) { if (devConnect != null) vm.connect("Dev", devConnect, "sbmcp_dev") }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val toast = rememberToaster()
    val cameraDenied = stringResource(OnbRes.string.account_qr_camera_denied)
    val scan = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> toast(resolveString(OnbRes.string.account_qr_invalid, p.reason))
            }
            QrScanResult.CameraDenied -> toast(cameraDenied)
            QrScanResult.Cancelled -> Unit
        }
    }
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        OnboardingScreen(
            vm = vm,
            isFirstProfile = true,
            onDone = { invite = null },
            onBack = null,
            onScanQr = scan,
            invite = invite,
            firstProfileTitle = stringResource(ChatRes.string.chat_app_name),
            firstProfileSubtitle = stringResource(ChatRes.string.chat_onboarding_subtitle),
            defaultServerUrl = "",
            oidcApp = "chat",
        )
    }
}

/** The microphone was refused: a one-line notice with where to allow it (the system asks only once). */
@Composable
private fun VoiceDenied(onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    androidx.compose.foundation.layout.Box(
        Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(16.dp),
        contentAlignment = androidx.compose.ui.Alignment.BottomCenter,
    ) {
        androidx.compose.material3.Surface(
            Modifier.clickable(onClick = onDismiss), shape = androidx.compose.foundation.shape.RoundedCornerShape(Radii.field), color = c.s2,
            border = androidx.compose.foundation.BorderStroke(1.dp, c.line),
        ) {
            androidx.compose.material3.Text(stringResource(ChatRes.string.chat_voice_denied, assistantLabel()), Modifier.padding(16.dp),
                style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall, color = c.t1)
        }
    }
}
