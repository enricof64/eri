package io.github.enricof64.eri.ioschat

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatListFilter
import io.github.enricof64.eri.chatui.ChatRoot
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.panel.ChatPanel
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.panel.PanelRegistry
import io.github.enricof64.eri.chatui.rememberChatController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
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
    val seenStore: io.github.enricof64.eri.chatui.ChatSeenStore? = null,
    /** SPEC §432: the agent filter of the chat list, kept on the device; null = memory only. */
    val agentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore? = null,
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
)

/** ERI Chat on iOS: the shared chat screen (:core:chatui) on the active profile. */
@Composable
fun ChatApp(env: ChatAppEnv) {
    BrainTheme(ThemeMode.SYSTEM) {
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
        val controller = rememberChatController(
            backend, env.hello, env.voice, tools = env.tools, approvalGate = env.approvalGate, offlineStores = offlineStores,
            // the fixture's recent chats start unread so a screenshot shows the dots
            focusStore = env.focusStore,
            agentFilterStore = if (env.devFixture) null else env.agentFilterStore,
            seenStore = if (env.devFixture) io.github.enricof64.eri.chatui.MemoryChatSeenStore(baseline = kotlin.time.Clock.System.now().epochSeconds - 3500.0) else env.seenStore,
            composerPrefs = if (env.devFixture) io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs()
                else env.composerPrefs ?: io.github.enricof64.eri.chatui.composer.MemoryComposerPrefs(),
            deviceTools = env.deviceTools,
        )
        // SPEC §400: «Ask ERI …» from Siri, Spotlight or Shortcuts: a new chat, the question sent as its first message
        val launchRequest by io.github.enricof64.eri.chatui.shortcuts.ChatLaunchInbox.pending.collectAsState()
        LaunchedEffect(controller, launchRequest) {
            if (launchRequest == null) return@LaunchedEffect
            val r = io.github.enricof64.eri.chatui.shortcuts.ChatLaunchInbox.take() ?: return@LaunchedEffect
            controller.newChat()
            if (r.text.isNotBlank()) controller.send(r.text)
        }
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
        // Artifacts (SPEC §18): the host exists only where the platform gives a sandboxed web view and the backend has the API
        val artifactSource = backend.artifacts
        val artifactPlatform = env.artifactPlatform
        val artifacts = if (artifactSource != null && artifactPlatform != null) {
            io.github.enricof64.eri.chatui.artifacts.rememberArtifactsHost(
                artifactSource, artifactPlatform, env.hello().lang, sendFollowUp = { controller.send(it) },
            )
        } else null
        // The cited Brain document (text at the passage) and its original PDF, in the app (SPEC §153.3, §156, §400)
        val sourceScope = rememberCoroutineScope()
        val sourceErrors = io.github.enricof64.eri.chatui.rememberChatErrorTexts()
        val sourceUnavailable = stringResource(ChatRes.string.sources_unavailable)
        val sources = remember(backend) {
            if (backend.supportsSources) io.github.enricof64.eri.chatui.sources.SourceViewerModel(sourceScope, backend, { e -> sourceErrors.text(e, io.github.enricof64.eri.shared.net.ChatErrorWhat.OPEN) }, sourceUnavailable) else null
        }
        LaunchedEffect(sources, env.devSource) {
            val m = sources ?: return@LaunchedEffect
            val dev = env.devSource ?: return@LaunchedEffect
            m.open(io.github.enricof64.eri.chatui.phone.PhoneFixtures.SOURCE)
            if (dev == "pdf") { kotlinx.coroutines.delay(1500); m.openPdf() }
        }
        val devPhoneText = remember { mutableStateOf<String?>(null) }
        LaunchedEffect(env.devPhone) {
            val tools = env.deviceTools ?: return@LaunchedEffect
            val mode = env.devPhone ?: return@LaunchedEffect
            kotlinx.coroutines.delay(1500)
            val args = if (mode == "timer") kotlinx.serialization.json.buildJsonObject {
                put("seconds", kotlinx.serialization.json.JsonPrimitive(5)); put("label", kotlinx.serialization.json.JsonPrimitive("Tea"))
            } else kotlinx.serialization.json.JsonObject(emptyMap())
            val out = tools.run(if (mode == "timer") io.github.enricof64.eri.chatui.phone.PhoneTimerTool.NAME else "current_location", args)
            devPhoneText.value = "$mode ok=${out.ok} ${out.error.orEmpty()} ${out.result ?: ""} ${out.notice.orEmpty()}"
        }
        val codeScope = rememberCoroutineScope()
        val codeArea = remember(backend, env.devFixture) { codeArea(env.repository, env.devFixture, codeScope, env.approvalGate) }
        val panel = remember(controller, backend, codeArea, artifacts) {
            backend.panel?.let { ChatPanel(controller, it, PanelRegistry.standard(listOf(codeArea) + env.panelAreas + listOfNotNull(artifacts?.area))) }
        }
        // a Code row of the list opens its session in the Code area
        LaunchedEffect(controller, panel, codeArea) {
            if (panel != null) controller.codeHook = { sid -> codeArea.controller.openSession(sid); panel.open(PanelRegistry.CODE) }
        }
        LaunchedEffect(panel) { env.devPanel?.let { panel?.open(it) } }
        LaunchedEffect(panel, codeArea) {
            env.devCodeSession?.let { codeArea.controller.openSession(it); panel?.open(PanelRegistry.CODE) }
            if (env.devCodeNew) { codeArea.controller.openNew(); panel?.open(PanelRegistry.CODE) }
            env.devCodeTab?.let { t ->
                io.github.enricof64.eri.chatui.code.CodeTab.entries.firstOrNull { it.name.equals(t, true) }?.let { tab ->
                    kotlinx.coroutines.delay(1500)
                    codeArea.controller.selectTab(tab)
                }
            }
        }
        LaunchedEffect(artifacts) {
            val a = artifacts ?: return@LaunchedEffect
            val spec = env.devArtifact ?: return@LaunchedEffect
            val id = spec.substringBefore(':')
            val version = spec.substringAfter(':', "").toIntOrNull()
            if (env.devArtifactMode == "code") a.viewer.setMode(io.github.enricof64.eri.chatui.artifacts.ArtifactViewMode.CODE)
            io.github.enricof64.eri.chatui.artifacts.ArtifactFixtures.ref(id, version)?.let(a::open)
        }
        // an artifact of another conversation does not stay open over this one (as Android's `conversationChanged`)
        val openId = controller.state.collectAsState().value.conversation.conversation?.id
        LaunchedEffect(artifacts, openId) { if (openId != null) artifacts?.viewer?.conversationChanged(openId) }
        androidx.compose.runtime.CompositionLocalProvider(
            io.github.enricof64.eri.chatui.artifacts.LocalArtifactCards provides artifacts,
            io.github.enricof64.eri.chatui.sources.LocalSourceOpener provides sources?.let { m -> io.github.enricof64.eri.chatui.sources.SourceOpener { s -> m.open(s) } },
        ) {
            val settingsHost = remember(env.accounts) {
                io.github.enricof64.eri.chatui.more.ChatSettingsHost(account = env.accounts?.let { m -> { ChatAccountCard(m) } })
            }
            val startPage = remember(env.devPage) {
                io.github.enricof64.eri.chatui.more.ChatPage.entries.firstOrNull { it.name.equals(env.devPage, true) }
            }
            ChatRoot(controller, panel = panel, settings = settingsHost, startPage = startPage)
        }
        artifacts?.Overlay()
        sources?.let { io.github.enricof64.eri.chatui.sources.SourceViewerOverlay(it, env.pdf) }
        devPhoneText.value?.let { t -> androidx.compose.material3.Text(t, Modifier.windowInsetsPadding(WindowInsets.safeDrawing).padding(8.dp), color = BrainTheme.colors.t1) }
        val voice = env.voice
        if (voice != null) {
            val session by voice.session.collectAsState()
            val denied by voice.denied.collectAsState()
            session?.let { s -> ChatVoiceOverlay(s, onEnd = { voice.end(); controller.refreshList() }) }
            if (denied) VoiceDenied(onDismiss = voice::dismissDenied)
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
            Modifier.clickable(onClick = onDismiss), shape = androidx.compose.foundation.shape.RoundedCornerShape(16.dp), color = c.s2,
            border = androidx.compose.foundation.BorderStroke(1.dp, c.line),
        ) {
            androidx.compose.material3.Text(stringResource(ChatRes.string.chat_voice_denied), Modifier.padding(16.dp),
                style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall, color = c.t1)
        }
    }
}
