// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.chat.BuildConfig
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.artifacts.AndroidArtifactViewerPlatform
import io.github.enricof64.eri.chat.artifacts.ArtifactViewerPlatform
import io.github.enricof64.eri.chat.artifacts.InlineCardHost
import io.github.enricof64.eri.chat.artifacts.InlineCardSlot
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chat.code.SharedDownloads
import io.github.enricof64.eri.chat.code.downloadShared
import io.github.enricof64.eri.chat.code.pickAttachment
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.PdfView
import io.github.enricof64.eri.chat.conversation.SharedFile
import io.github.enricof64.eri.chat.push.ChatPushManager
import io.github.enricof64.eri.chat.settings.ChatUiPrefs
import io.github.enricof64.eri.chat.voice.ChatVoiceChat
import io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerModel
import io.github.enricof64.eri.shared.history.ArtifactRef
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.emitAll

/**
 * The Android side of [ChatHome] (SPEC 515): what used to be inline in the 1,400-line screen. Each member is the code that
 * stood at that place, unchanged: the push manager, the container's profile store, the voice chat, the artifact viewer's
 * web view, the Code session's picker and downloads, the share sheet and the Android-only preferences.
 */
class AndroidChatHomePlatform(private val context: Context) : ChatHomePlatform {
    @Composable
    override fun activeProfile(): HomeProfile? {
        val st by context.chatContainer.profiles.state.collectAsStateWithLifecycle()
        return st.active?.let { HomeProfile(it.id, it.serverUrl) }
    }

    @Composable
    override fun pushEnabled(): Boolean = ChatPushManager.state.collectAsStateWithLifecycle().value.enabled

    override fun pushRefresh() = ChatPushManager.refresh(context.applicationContext)

    override fun pushFirstTimePrompt(profileId: String): Boolean {
        ChatPushManager.refresh(context.applicationContext)
        if (!ChatPushManager.state.value.enabled && !ChatPushManager.isPrompted(context, profileId)) {
            ChatPushManager.markPrompted(context, profileId)
            return true
        }
        return false
    }

    @Composable
    override fun PushOffBanner(onEnable: () -> Unit, modifier: Modifier) =
        io.github.enricof64.eri.chat.ui.PushOffBanner(onEnable = onEnable, modifier = modifier)

    @Composable
    override fun PushPromptDialog(onDismiss: () -> Unit, onEnable: () -> Unit) =
        io.github.enricof64.eri.chat.ui.PushPromptDialog(onDismiss = onDismiss, onEnable = onEnable)

    @Composable
    override fun rememberOnline(): Boolean = io.github.enricof64.eri.chat.ui.rememberOnline().value

    @Composable
    override fun rememberReadAloud(): io.github.enricof64.eri.chatui.ReadAloud? {
        // ERI's own voice from the server (the voice chat's TTS), the device's TextToSpeech only when the server cannot be reached
        val system = io.github.enricof64.eri.chatui.rememberSpeechOut()
        val scope = androidx.compose.runtime.rememberCoroutineScope()
        val owner = androidx.lifecycle.compose.LocalLifecycleOwner.current
        val readAloud = remember(system, scope) {
            val ctx = context.applicationContext
            val player = io.github.enricof64.eri.assist.voice.TrackPlayback(android.media.AudioAttributes.USAGE_MEDIA)
            val box = arrayOfNulls<io.github.enricof64.eri.chatui.ServerReadAloud>(1)
            val focus = ReadAloudAudioFocus(ctx) { box[0]?.stop() }
            io.github.enricof64.eri.chatui.ServerReadAloud(
                scope = scope,
                fetch = { text ->
                    // built inside the flow: `sections` suspends, and a missing profile fails the piece like any other error
                    kotlinx.coroutines.flow.flow<io.github.enricof64.eri.shared.net.SpeechClip> {
                        val api = context.chatContainer.sections(null) ?: throw IllegalStateException("no profile")
                        emitAll(api.speechStream(text, java.util.Locale.getDefault().language.ifBlank { null }))
                    }
                },
                player = player,
                fallback = system,
                focus = focus,
            ).also { box[0] = it }
        }
        DisposableEffect(readAloud, owner) {
            // leaving the screen or the app silences it; nothing keeps playing in the background
            val obs = androidx.lifecycle.LifecycleEventObserver { _, e -> if (e == androidx.lifecycle.Lifecycle.Event.ON_STOP) readAloud.stop() }
            owner.lifecycle.addObserver(obs)
            onDispose { owner.lifecycle.removeObserver(obs); readAloud.stop(); readAloud.release() }
        }
        return readAloud
    }

    @Composable
    override fun rememberChatFocus(): ChatFocusSwitch = io.github.enricof64.eri.chat.ui.rememberChatFocus()

    override fun shareText(title: String, text: String) = io.github.enricof64.eri.chat.ui.shareText(context, title, text)

    override fun describeError(e: Throwable): String = io.github.enricof64.eri.chat.describeError(context, e)

    override val prefsRevision: StateFlow<Int> get() = ChatUiPrefs.revision
    override fun galleryResume(): Boolean = ChatUiPrefs.galleryResume(context)
    override fun setGalleryResume(on: Boolean) = ChatUiPrefs.setGalleryResume(context, on)

    override fun voiceChat(conversation: ConversationViewModel): VoiceChatSession =
        ChatVoiceChat(context, context.chatContainer, conversation)

    @Composable
    override fun rememberWithMic(onDenied: () -> Unit): (() -> Unit) -> Unit =
        io.github.enricof64.eri.chat.voice.rememberWithMic(onDenied)

    override val artifactViewer: ArtifactViewerPlatform = AndroidArtifactViewerPlatform(context)

    override fun inlineCards(artifacts: ArtifactViewerModel, onCardMessage: (ArtifactRef, ArtifactCardChannel.Message) -> Unit): InlineCardSlot =
        InlineCardHost(
            states = artifacts.inline,
            keyOf = artifacts::inlineKey,
            load = artifacts::loadInline,
            onCardMessage = onCardMessage,
        )

    @Composable
    override fun artifactToCodeTask(): String = stringResource(R.string.artifact_to_code_task)

    @Composable
    override fun codeExtras(o: OpenSession?, vm: CodeViewModel, onOpenCode: () -> Unit, onRetry: () -> Unit): ConversationExtras =
        io.github.enricof64.eri.chat.ui.codeExtras(o, vm, onOpenCode, onRetry)

    override fun pickCodeAttachment(vm: CodeViewModel, uri: String, limitMessage: String, onToast: (String) -> Unit) =
        vm.pickAttachment(context, Uri.parse(uri), limitMessage, onToast)

    override fun downloadCodeShared(vm: CodeViewModel, f: SharedFile, onToast: (String) -> Unit) {
        onToast(context.getString(R.string.code_shared_downloading, f.name))
        vm.downloadShared(f, save = { w -> SharedDownloads.save(context, f, w) }) { uri, err ->
            if (uri != null) {
                onToast(context.getString(if (f.isApk) R.string.code_shared_saved_apk else R.string.code_shared_saved, f.name))
                SharedDownloads.open(context, f, uri)
            } else onToast(context.getString(R.string.code_shared_failed, err.orEmpty()))
        }
    }

    override val pdfPlatform: io.github.enricof64.eri.chatui.sources.PdfPlatform by lazy { AndroidPdfPlatform(context.applicationContext) }

    @Composable
    override fun PdfViewerDialog(v: PdfView, onDismiss: () -> Unit) = io.github.enricof64.eri.chat.ui.PdfViewerDialog(v, onDismiss)

    @Composable
    override fun StudioSkills() = io.github.enricof64.eri.chat.ui.StudioSkills()

    @Composable
    override fun StudioExportDialog(agentName: String, fileName: String, text: String, onDismiss: () -> Unit) =
        io.github.enricof64.eri.chat.ui.StudioExportDialog(agentName, fileName, text, onDismiss)

    @Composable
    override fun StudioImportDialog(busy: Boolean, onDismiss: () -> Unit, onImport: (String) -> Unit) =
        io.github.enricof64.eri.chat.ui.StudioImportDialog(busy, onDismiss, onImport)

    override fun openWorkProject(appUri: String, webUrl: String?): Boolean {
        val opened = runCatching {
            context.startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(appUri))
                    .setPackage(BuildConfig.SECOND_BRAIN_PACKAGE)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
        }.isSuccess
        if (opened) return true
        if (webUrl == null) return false
        runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(webUrl))) }
        return true
    }
}
