// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the composer's dictation is doing; [error] is shown once and cleared. */
data class DictationUi(val phase: Phase = Phase.IDLE, val error: Error? = null) {
    enum class Phase { IDLE, RECORDING, TRANSCRIBING }
    enum class Error { MIC_DENIED, NO_SPEECH, OFFLINE, FAILED }
}

/**
 * Voice into the text field (not the voice conversation): tap to record, tap again to stop, the audio goes to the server's
 * speech-to-text and the text is emitted on [texts] for the composer to put in the field. Nothing is ever sent by itself.
 * [transcribe] is `POST /v1/app/transcribe` (the route Android's chat uses); [isOffline] tells a network failure from the rest.
 */
class ComposerDictation(
    private val scope: CoroutineScope,
    private val tools: ComposerTools,
    private val transcribe: suspend (wav: ByteArray, lang: String?) -> String,
    private val isOffline: (Throwable) -> Boolean = { false },
    private val maxRecordingMs: Long = MAX_RECORDING_MS,
) {
    private val _state = MutableStateFlow(DictationUi())
    val state: StateFlow<DictationUi> = _state.asStateFlow()
    private val _texts = MutableSharedFlow<String>(extraBufferCapacity = 4)
    /** The recognised text, one value per dictation. */
    val texts: SharedFlow<String> = _texts.asSharedFlow()

    private var job: Job? = null
    private var limit: Job? = null

    /** Tap on the microphone: start, or (while recording) stop and transcribe. A tap while transcribing does nothing. */
    fun toggle() {
        when (_state.value.phase) {
            DictationUi.Phase.IDLE -> start()
            DictationUi.Phase.RECORDING -> stop()
            DictationUi.Phase.TRANSCRIBING -> Unit
        }
    }

    private fun start() {
        if (!tools.canDictate) return
        // set at once so a double tap cannot start two recordings; the platform confirms (or refuses) in a moment
        _state.value = DictationUi(DictationUi.Phase.RECORDING)
        tools.startRecording { ok ->
            if (ok) {
                limit = scope.launch { delay(maxRecordingMs); stop() }
            } else {
                _state.value = DictationUi(error = DictationUi.Error.MIC_DENIED)
            }
        }
    }

    /** Stops recording and transcribes what was said. */
    fun stop() {
        if (_state.value.phase != DictationUi.Phase.RECORDING) return
        limit?.cancel()
        val wav = tools.stopRecording()
        if (wav == null) { _state.value = DictationUi(error = DictationUi.Error.NO_SPEECH); return }
        _state.value = DictationUi(DictationUi.Phase.TRANSCRIBING)
        job = scope.launch {
            try {
                val said = transcribe(wav, tools.language).trim()
                if (said.isBlank()) _state.value = DictationUi(error = DictationUi.Error.NO_SPEECH)
                else { _state.value = DictationUi(); _texts.emit(said) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.value = DictationUi(error = if (isOffline(e)) DictationUi.Error.OFFLINE else DictationUi.Error.FAILED)
            }
        }
    }

    /** The X: throws away the recording (or the transcription in flight); nothing reaches the field. */
    fun cancel() {
        limit?.cancel()
        job?.cancel()
        if (_state.value.phase == DictationUi.Phase.RECORDING) tools.cancelRecording()
        _state.value = DictationUi()
    }

    fun clearError() = _state.update { it.copy(error = null) }

    companion object {
        /** A WAV is 32 KB/s: three minutes are about 5.8 MB, well under what the server takes. */
        const val MAX_RECORDING_MS = 3 * 60 * 1000L

        /** The recognised [text] after what is in the field, one space between when needed. */
        fun insert(current: String, text: String): String = when {
            current.isBlank() -> text
            current.last().isWhitespace() -> current + text
            else -> "$current $text"
        }
    }
}
