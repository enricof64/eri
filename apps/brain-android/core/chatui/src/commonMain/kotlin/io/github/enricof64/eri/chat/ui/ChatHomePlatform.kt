// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chat.artifacts.ArtifactViewerPlatform
import io.github.enricof64.eri.chat.artifacts.InlineCardSlot
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.chat.conversation.SharedFile
import io.github.enricof64.eri.chat.voice.VoiceChatUiState
import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerModel
import io.github.enricof64.eri.shared.history.ArtifactRef
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.flow.StateFlow

/** The focus switch of a wide window (SPEC §78.5): the list is hidden and only the conversation stays. */
interface ChatFocusSwitch {
    val on: Boolean
    fun toggle()
}

/** The profile in use, as far as the chat home needs it. */
class HomeProfile(val id: String, val serverUrl: String?)

/** The hands-free voice mode of one conversation (Android: `ChatVoiceChat`; the bar and the full screen draw [state]). */
interface VoiceChatSession {
    /** null = no voice chat. */
    val state: StateFlow<VoiceChatUiState?>
    /** Starts on [scope] (the screen's): the conversation first, then the socket and the microphone. */
    fun start(scope: CoroutineScope, onError: (String) -> Unit)
    fun end()
    fun tapMic()
    fun toggleMute()
    fun stopAnswer()
    /** Loudspeaker <-> earpiece (only offered when [VoiceChatUiState.routeToggle]); no-op where the platform has no such choice. */
    fun toggleSpeaker() {}
    /** What ERI is saying right now, 0..1 (the bar's meter). */
    fun outputLevel(): Float
}

/**
 * Everything [ChatHome] needs from the platform and cannot do in common code (SPEC 515): the push-notification state of
 * the app, the voice mode, the artifact viewer's web view, the inline cards, the phone-side parts of an ERI Code session,
 * the share sheet, the connectivity state and the little preferences of the chat.
 *
 * Android implements it (`AndroidChatHomePlatform` in `:app-chat`). iOS does not draw [ChatHome] yet (its chat keeps
 * `ChatScreens`), so there is no iOS implementation and nothing here is called on iOS.
 */
interface ChatHomePlatform : StudioPlatform {
    /** The profile in use; null while there is none. */
    @Composable fun activeProfile(): HomeProfile?

    // Push notifications (banner and first-time prompt).
    @Composable fun pushEnabled(): Boolean
    fun pushRefresh()
    /** Refreshes and says true ONCE per profile: notifications are off and the person was never asked. */
    fun pushFirstTimePrompt(profileId: String): Boolean
    @Composable fun PushOffBanner(onEnable: () -> Unit, modifier: Modifier)
    @Composable fun PushPromptDialog(onDismiss: () -> Unit, onEnable: () -> Unit)

    // The device.
    @Composable fun rememberOnline(): Boolean
    /** Reads an answer aloud (ERI's voice from the server, the system voice only as a fallback); null = not offered. */
    @Composable fun rememberReadAloud(): io.github.enricof64.eri.chatui.ReadAloud?
    @Composable fun rememberChatFocus(): ChatFocusSwitch
    fun shareText(title: String, text: String)
    fun describeError(e: Throwable): String

    /** The person's choice of «resume the last chat» in the agent gallery (SPEC §17.6), mirrored with the server. */
    val prefsRevision: StateFlow<Int>
    fun galleryResume(): Boolean
    fun setGalleryResume(on: Boolean)

    // Voice.
    fun voiceChat(conversation: ConversationViewModel): VoiceChatSession
    /** Asks for the microphone if needed, then runs the action; [onDenied] if refused. */
    @Composable fun rememberWithMic(onDenied: () -> Unit): (() -> Unit) -> Unit

    // Artifacts.
    /** The artifact viewer's platform parts (save as, share, the preview's web view). */
    val artifactViewer: ArtifactViewerPlatform
    /** Where the answers draw their OpenUI cards (a hardened web view); null = a chip that opens the viewer. */
    fun inlineCards(artifacts: ArtifactViewerModel, onCardMessage: (ArtifactRef, ArtifactCardChannel.Message) -> Unit): InlineCardSlot?
    /** The text of the task a «Manda a ERI Code» starts, with its two arguments (title, id) still to be filled. */
    @Composable fun artifactToCodeTask(): String

    // ERI Code.
    /** What a Code session plugs into the conversation pane. */
    @Composable fun codeExtras(o: OpenSession?, vm: CodeViewModel, onOpenCode: () -> Unit, onRetry: () -> Unit): ConversationExtras
    /** Reads a picked file (SPEC §25.18) and adds it to the pending list. */
    fun pickCodeAttachment(vm: CodeViewModel, uri: String, limitMessage: String, onToast: (String) -> Unit)
    /** A file the agent shared → Downloads, then the Downloads view (APK) or the file. */
    fun downloadCodeShared(vm: CodeViewModel, f: SharedFile, onToast: (String) -> Unit)

    /** A PDF page of a source (the system's PDF renderer on Android). */
    @Composable fun PdfViewerDialog(v: PdfView, onDismiss: () -> Unit)

    /** The page drawer behind [PdfViewerDialog], also offered to the mail card's attachment preview; null = none. */
    val pdfPlatform: io.github.enricof64.eri.chatui.sources.PdfPlatform? get() = null

    // The Agent Studio's file parts (the system's file pickers) and the skills panel: see [StudioPlatform].

    /** A work project's «Apri in ERI Work»: ERI Brain, else the web [webUrl]. False = neither could be opened (Brain not installed, no address). */
    fun openWorkProject(appUri: String, webUrl: String?): Boolean
}
