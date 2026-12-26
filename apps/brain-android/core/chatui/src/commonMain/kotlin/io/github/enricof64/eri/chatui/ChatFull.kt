// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.ApiCodeSource
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chatui.code.ApprovalGate
import io.github.enricof64.eri.chatui.code.BackendCodeSource
import io.github.enricof64.eri.chatui.code.CodeArea
import io.github.enricof64.eri.chatui.code.CodeController
import io.github.enricof64.eri.chatui.code.FixtureCodeBackend
import io.github.enricof64.eri.chatui.code.RepositoryCodeBackend
import io.github.enricof64.eri.chatui.panel.ChatPanel
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.panel.PanelRegistry
import io.github.enricof64.eri.chatui.resources.sources_unavailable
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.emitAll
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.Res as ChatRes

/**
 * What the full ERI Chat screen needs beyond the controller (SPEC 456): the platform's pickers for artifacts, PDFs and the
 * device tools, the side panel's extra areas, the account card of Settings. ERI Chat on iOS and the chat tab of ERI Brain
 * on iOS both build one, so the two screens are the same code ([ChatFull]).
 */
class ChatFullEnv(
    val approvalGate: ApprovalGate? = null,
    /** The platform's sandboxed web view and share sheet for artifacts (SPEC §18); null = the tile stays a placeholder. */
    val artifactPlatform: io.github.enricof64.eri.chatui.artifacts.ArtifactPlatform? = null,
    /** PDFKit's page drawing for a cited document's original PDF (SPEC §156, §400); null = no «Open the PDF» button. */
    val pdf: io.github.enricof64.eri.chatui.sources.PdfPlatform? = null,
    /** The phone's timer and location for the server's `device_action` (only used here by the debug seam). */
    val deviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** More side-panel areas, each replacing the placeholder of the same id. */
    val panelAreas: List<PanelArea> = emptyList(),
    /** The account card of the chat's Settings page (ERI Brain has it in its own Settings); null = none. */
    val account: (@Composable () -> Unit)? = null,
    /** DEBUG SEAM: the scripted fixture instead of a server (the Code area then uses its own fixture). */
    val fixture: Boolean = false,
    val devPanel: String? = null,
    val devArtifact: String? = null,
    val devArtifactMode: String? = null,
    val devCodeSession: String? = null,
    val devCodeTab: String? = null,
    val devCodeNew: Boolean = false,
    val devPage: String? = null,
    val devSource: String? = null,
    val devPhone: String? = null,
    /** The agents' autonomy flags kept on the device per profile (Crew tile, roster) between launches, as Android's file-backed one; null keeps none. */
    /** Keeps a secret card out of the app switcher and screen recordings (SPEC §838); null = no protection (the host cannot). */
    val secureScreen: io.github.enricof64.eri.chatui.secretcard.SecureScreen? = null,
    val autonomyCache: ((profileId: String) -> io.github.enricof64.eri.chat.data.AutonomyCache)? = null,
    /** Where the agent gallery's «Resume the last chat» choice is kept, per profile (the device's storage); null = remembered while the screen lives. */
    val galleryResume: ((profileId: String) -> io.github.enricof64.eri.chatui.panel.GalleryResumePrefs)? = null,
)

/** SPEC §853.7: how the screen fetches the server voice (the streamed read-aloud); null without a repository (the fixture). */
private fun serverSpeechFetch(repository: BrainRepository?): ((String, String?) -> kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.net.SpeechClip>)? =
    repository?.let { r -> { text, lang -> kotlinx.coroutines.flow.flow { emitAll(r.sections().speechStream(text, lang)) } } }

/** ERI Code's side-panel area (kept out of the screen so the Artifacts module can register its own area beside it). */
internal fun codeArea(repository: BrainRepository, fixture: Boolean, scope: CoroutineScope, describe: (Throwable) -> String): CodeArea =
    if (fixture) CodeArea(CodeViewModel(BackendCodeSource(FixtureCodeBackend()), describe, scope = scope))
    else CodeArea(CodeViewModel(ApiCodeSource(repository) { repository.sections() }, describe, scope = scope))

/**
 * The whole ERI Chat screen on a [controller]: the list with its filters, the conversation, the side panel (projects, agents,
 * schedules, ERI Code, artifacts), the artifact and source viewers. Shared by ERI Chat and by the chat tab of ERI Brain on iOS.
 * The caller owns the controller (its composer tools, prefs and voice) and the voice overlay.
 */
@Composable
fun ChatFull(controller: ChatHost, backend: ChatBackend, repository: BrainRepository, hello: () -> ClientMessage.Hello, env: ChatFullEnv) {
    // Artifacts (SPEC §18): the host exists only where the platform gives a sandboxed web view and the backend has the API
    val artifactSource = backend.artifacts
    val artifactPlatform = env.artifactPlatform
    val artifacts = if (artifactSource != null && artifactPlatform != null) {
        io.github.enricof64.eri.chatui.artifacts.rememberArtifactsHost(
            artifactSource, artifactPlatform, hello().lang, sendFollowUp = { controller.send(it) },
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
    val codeErrors = io.github.enricof64.eri.chatui.rememberChatErrorTexts()
    val codeArea = remember(backend, env.fixture) { codeArea(repository, env.fixture, codeScope) { e -> codeErrors.text(e) } }
    val activeProfileId = repository.profiles.state.collectAsState().value.active?.id
    val autonomyCache = remember(activeProfileId, env.autonomyCache) {
        activeProfileId?.let { env.autonomyCache?.invoke(it) } ?: io.github.enricof64.eri.chat.data.NoAutonomyCache
    }
    val galleryResume = remember(activeProfileId, env.galleryResume) {
        activeProfileId?.let { env.galleryResume?.invoke(it) } ?: io.github.enricof64.eri.chatui.panel.MemoryGalleryResumePrefs()
    }
    // SPEC §853.7: read-aloud in ERI's own voice, streamed; a fixture has no server, so it keeps the system voice
    val serverSpeech = remember(repository, env.fixture) { serverSpeechFetch(repository.takeUnless { env.fixture }) }
    val panel = remember(controller, backend, codeArea, artifacts, autonomyCache, galleryResume) {
        backend.panel?.let { ChatPanel(controller, it, PanelRegistry.standard(listOf(codeArea) + env.panelAreas + listOfNotNull(artifacts?.area) + io.github.enricof64.eri.chatui.panel.SafetyArea()), autonomyCache, galleryResume) }
    }
    // SPEC 760 (step C2): a Code conversation opens in the chat's own pane with the session's extras
    remember(controller, codeArea) { controller.codeVm = codeArea.vm }
    // a Code row of the list: the view model opens its session and the session's conversation comes into the pane; a mirrored terminal
    // session (SPEC §495) is the Code page's
    LaunchedEffect(controller, panel, codeArea) {
        controller.codeHook = { sid ->
            if (sid.startsWith(io.github.enricof64.eri.shared.history.CodeCli.ID_PREFIX)) {
                codeArea.vm.openCli(io.github.enricof64.eri.shared.history.CodeSession(id = sid, origin = io.github.enricof64.eri.shared.history.CodeCli.ORIGIN, readOnly = true))
                panel?.open(PanelRegistry.CODE)
            } else codeArea.vm.open(sid)
        }
    }
    // a session opened from the Code page, a notification or a new session: its conversation comes into the pane (Android's ChatHome does the same)
    val codeState by codeArea.vm.state.collectAsState()
    val codeOpen = codeState.open
    LaunchedEffect(codeOpen?.session?.id, codeOpen?.session?.conversationId, codeState.page) {
        val o = codeOpen ?: return@LaunchedEffect
        if (codeState.page != io.github.enricof64.eri.chat.code.CodePage.SESSION) return@LaunchedEffect
        val cid = o.session.conversationId ?: return@LaunchedEffect
        panel?.open(null)
        if (controller.state.value.conversation.conversation?.id != cid) controller.open(cid)
    }
    LaunchedEffect(panel) { env.devPanel?.let { panel?.open(it) } }
    LaunchedEffect(panel, codeArea) {
        env.devCodeSession?.let { codeArea.vm.open(it) }
        if (env.devCodeNew) { codeArea.vm.newSession(); panel?.open(PanelRegistry.CODE) }
        env.devCodeTab?.let { t ->
            io.github.enricof64.eri.chat.code.CodeTab.entries.firstOrNull { it.name.equals(t, true) }?.let { tab ->
                kotlinx.coroutines.delay(2500)
                codeArea.vm.selectTab(tab)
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
        LocalServerSpeech provides serverSpeech,
        io.github.enricof64.eri.chatui.secretcard.LocalSecureScreen provides (env.secureScreen ?: io.github.enricof64.eri.chatui.secretcard.LocalSecureScreen.current),
        io.github.enricof64.eri.chatui.sources.LocalPdfPlatform provides env.pdf,
        io.github.enricof64.eri.chatui.sources.LocalSourceOpener provides sources?.let { m -> io.github.enricof64.eri.chatui.sources.SourceOpener { s -> m.open(s) } },
    ) {
        val settingsHost = remember(env.account) { io.github.enricof64.eri.chatui.more.ChatSettingsHost(account = env.account) }
        val startPage = remember(env.devPage) {
            io.github.enricof64.eri.chatui.more.ChatPage.entries.firstOrNull { it.name.equals(env.devPage, true) }
        }
        ChatRoot(controller, panel = panel, settings = settingsHost, startPage = startPage)
    }
    artifacts?.Overlay()
    sources?.let { io.github.enricof64.eri.chatui.sources.SourceViewerOverlay(it, env.pdf) }
    devPhoneText.value?.let { t -> androidx.compose.material3.Text(t, Modifier.windowInsetsPadding(WindowInsets.safeDrawing).padding(8.dp), color = BrainTheme.colors.t1) }
}
