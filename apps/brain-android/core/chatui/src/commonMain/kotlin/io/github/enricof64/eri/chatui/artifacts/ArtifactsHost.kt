// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.chat.artifacts.InlineCardSlot
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chatui.ChatErrors
import io.github.enricof64.eri.chatui.panel.PanelArea
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.artifact_action_asked
import io.github.enricof64.eri.chatui.resources.artifact_action_failed
import io.github.enricof64.eri.chatui.resources.artifact_action_waiting
import io.github.enricof64.eri.chatui.resources.chat_error_auth
import io.github.enricof64.eri.chatui.resources.chat_error_generic
import io.github.enricof64.eri.chatui.resources.chat_error_server
import io.github.enricof64.eri.chatui.resources.chat_offline_body
import io.github.enricof64.eri.shared.history.ArtifactRef
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** What the sandboxed preview is asked to show. */
class ArtifactSurfaceSpec(
    /** The server's viewer document (SPEC §18.3), already fetched with the token. */
    val html: String,
    /** A new web view for every key: nothing (not even `window.name`) carries over from one document to the next. */
    val documentKey: Any,
    val artifactType: String,
    val background: Color,
    /** The web view's content process died: drop the preview, never reload it by itself. */
    val onRendererGone: () -> Unit,
    /** The sandbox could not be put in place (e.g. the content rule list did not compile): the page was NOT loaded. */
    val onSandboxFailed: () -> Unit,
    /** `ui` cards only: a validated message ([ArtifactCardChannel]); null = the channel is not attached. */
    val onCardMessage: ((ArtifactCardChannel.Message) -> Unit)? = null,
    /** Inline cards only: the page's content height in CSS px, read by the app (not the page) a few times after load. */
    val onContentHeight: ((String?) -> Unit)? = null,
)

/**
 * What the platform gives the shared artifact screens: the web view and the system share sheet. iOS implements it with
 * WKWebView (`:app-ios-chat`, `IosArtifactPlatform`); a host without one simply passes no [ArtifactsHost].
 */
interface ArtifactPlatform {
    /** The sandboxed preview ([ArtifactSandbox] is its contract). */
    @Composable
    fun Surface(spec: ArtifactSurfaceSpec, modifier: Modifier)

    /** The system sheet for a file (share, save to Files, open in…): [name] is already a safe single path segment. */
    fun shareFile(name: String, mime: String, bytes: ByteArray)
}

/** The artifacts of this chat screen, for the message rows (chips that open the viewer, OpenUI cards); null = the host has none. */
val LocalArtifactCards = staticCompositionLocalOf<ArtifactsHost?> { null }

/**
 * Everything the artifacts feature of ERI Chat on iOS holds: the viewer, the library, the inline cards' budget, and the
 * two things it draws: the panel's «Artifacts» area ([area]) and the full-screen viewer ([Overlay]).
 */
class ArtifactsHost(
    scope: CoroutineScope,
    source: ArtifactSource,
    val platform: ArtifactPlatform,
    describe: (Throwable) -> String,
    lang: String,
    dark: Boolean,
    /** A tapped follow-up becomes the person's next message. */
    private val sendFollowUp: (String) -> Unit,
    private val actionTexts: Triple<String, String, String> = Triple("", "", ""),
) {
    val viewer = ArtifactViewerModel(scope, source, describe, lang, if (dark) "dark" else "light")
    val library = ArtifactLibraryModel(scope, source, describe)
    internal val budget = InlineWebViewBudget()
    internal val heights = HashMap<String, Int>()
    private val hostScope = scope
    private val _notice = MutableStateFlow<String?>(null)
    /** One line about the last card action (approval asked / already waiting / failed); cleared by [clearNotice]. */
    val notice: StateFlow<String?> = _notice.asStateFlow()
    fun clearNotice() { _notice.value = null }

    val area: PanelArea = ArtifactsArea(this)

    fun open(ref: ArtifactRef) = viewer.open(ref)

    /** A validated message of THIS card (or of the viewer's, when [ref] is the open artifact). */
    internal fun onCardMessage(ref: ArtifactRef, m: ArtifactCardChannel.Message) {
        when (m) {
            is ArtifactCardChannel.Message.FollowUp -> {
                if (viewer.state.value.ref?.id == ref.id) viewer.close()
                sendFollowUp(m.text)
            }
            is ArtifactCardChannel.Message.Action -> hostScope.launch {
                _notice.value = when (viewer.cardAction(ref, m)) {
                    "created" -> actionTexts.first
                    "duplicate" -> actionTexts.second
                    else -> actionTexts.third
                }
            }
        }
    }

    /** The OpenUI cards of an answer, for `MessageItem`. */
    internal val inlineCards: InlineCardSlot = HostInlineCards(this)

    /** The full-screen viewer, drawn above the chat while an artifact is open. */
    @Composable
    fun Overlay() = ArtifactViewerOverlay(this)

    fun setDark(dark: Boolean) = viewer.setTheme(dark)
}

/** Builds the [ArtifactsHost] of a chat screen: strings from the localised resources, the theme from the system. */
@Composable
fun rememberArtifactsHost(
    source: ArtifactSource,
    platform: ArtifactPlatform,
    lang: String,
    sendFollowUp: (String) -> Unit,
): ArtifactsHost {
    val scope = rememberCoroutineScope()
    val auth = stringResource(Res.string.chat_error_auth)
    val generic = stringResource(Res.string.chat_error_generic)
    val offline = stringResource(Res.string.chat_offline_body)
    val server = stringResource(Res.string.chat_error_server)
    val asked = stringResource(Res.string.artifact_action_asked)
    val waiting = stringResource(Res.string.artifact_action_waiting)
    val failed = stringResource(Res.string.artifact_action_failed)
    val dark = isSystemInDarkTheme()
    val send = androidx.compose.runtime.rememberUpdatedState(sendFollowUp)
    val host = remember(source) {
        ArtifactsHost(
            scope, source, platform,
            describe = { e -> ChatErrors.describe(e, auth = auth, offline = offline, server = server, generic = generic) },
            lang = lang, dark = dark, sendFollowUp = { send.value(it) }, actionTexts = Triple(asked, waiting, failed),
        )
    }
    LaunchedEffect(dark) { host.setDark(dark) }
    return host
}
