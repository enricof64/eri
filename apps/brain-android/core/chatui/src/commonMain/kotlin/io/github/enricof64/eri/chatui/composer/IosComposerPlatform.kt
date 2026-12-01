// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.graphics.ImageBitmap
import io.github.enricof64.eri.chat.data.PendingAttachment
import io.github.enricof64.eri.chat.ui.ComposerPlatform
import io.github.enricof64.eri.chat.ui.ComposerPlatformProvider
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.shared.assist.voice.DictationError
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationState

/**
 * What the shared [io.github.enricof64.eri.chat.ui.Composer] asks of the platform, answered by the controller's
 * [ComposerTools] (the system pickers, the camera, the microphone) and its [ComposerDictation]. The controller owns the
 * attachments (limits, notices, the bytes read at send), so a pick goes through [ChatHost.pick] and the `onAttach`
 * of the composer is not used.
 */
internal class IosComposerPlatform(private val controller: ChatHost) : ComposerPlatform, ComposerPlatformProvider {
    @Composable
    override fun provide(onAttach: (List<PendingAttachment>) -> Unit, onNotice: (String) -> Unit, onText: (String) -> Unit): ComposerPlatform {
        val dictation = controller.dictation
        val put by rememberUpdatedState(onText)
        // the recognised text goes INTO the field, never sent by itself
        if (dictation != null) LaunchedEffect(dictation) { dictation.texts.collect { put(it) } }
        return this
    }

    @Composable
    override fun dictationState(): DictationState {
        val d = controller.dictation ?: return DictationState()
        val st by d.state.collectAsState()
        return st.toShared()
    }

    override fun toggleDictation() { controller.dictation?.toggle() }
    override fun clearDictationError() { controller.dictation?.clearError() }

    // the microphone permission is asked by the recording itself (ComposerTools.startRecording)
    override fun withMic(action: () -> Unit) = action()

    override fun pickPhotos() = controller.pick(PickKind.PHOTOS)
    override fun takePhoto() = controller.pick(PickKind.CAMERA)
    override fun pickFiles() = controller.pick(PickKind.FILES)

    // a picked photo already carries its thumbnail
    override suspend fun thumbnail(a: PendingAttachment): ImageBitmap? = null
}

/** The dictation of the iOS controller in the words the shared composer reads. */
internal fun DictationUi.toShared(): DictationState = DictationState(
    phase = when (phase) {
        DictationUi.Phase.IDLE -> DictationPhase.IDLE
        DictationUi.Phase.RECORDING -> DictationPhase.RECORDING
        DictationUi.Phase.TRANSCRIBING -> DictationPhase.TRANSCRIBING
    },
    error = when (error) {
        null -> null
        DictationUi.Error.MIC_DENIED -> DictationError.MIC
        DictationUi.Error.NO_SPEECH -> DictationError.NO_SPEECH
        DictationUi.Error.OFFLINE -> DictationError.OFFLINE
        DictationUi.Error.FAILED -> DictationError.FAILED
    },
)
