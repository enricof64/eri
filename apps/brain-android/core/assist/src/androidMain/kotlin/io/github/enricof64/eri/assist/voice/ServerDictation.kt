// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.voice

import android.content.Context
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.shared.assist.voice.DictationState
import io.github.enricof64.eri.shared.assist.voice.DictationUnavailableException
import io.github.enricof64.eri.shared.assist.voice.Pcm
import io.github.enricof64.eri.shared.assist.voice.ServerLiveDictation
import io.github.enricof64.eri.shared.net.LiveSttChannel
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Dictation with ERI's own speech-to-text (SPEC 445): local recording
 * ([MicCapture] + VAD) streamed to the server over the live socket, with the
 * one-shot POST as the fallback. Never the phone's recogniser
 * (RecognizerIntent / SpeechRecognizer), which hands the audio to a third
 * party. Shared by ERI Note and ERI Task; the app only says how to reach its
 * server. One instance per screen, [close] when it leaves.
 */
class ServerDictation(
    context: Context,
    private val online: () -> Boolean,
    /** WAV in, text out (the server's STT); only called while [online]. */
    private val transcribeWav: suspend (wav: ByteArray, lang: String?) -> String,
    /** Opens the live socket; null = unreachable (the dictation falls back without partials). */
    private val openLive: suspend (lang: String?) -> LiveSttChannel?,
    private val lang: () -> String?,
    onText: (String) -> Unit,
) {
    private val appContext = context.applicationContext
    private val main = Handler(Looper.getMainLooper())

    @OptIn(ExperimentalCoroutinesApi::class)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default.limitedParallelism(1))

    /** Written only on the main thread: the final text and the end of the partial land together. */
    private val ui = MutableStateFlow(DictationState())

    private val session = DictationSession(
        scope = scope,
        // VOICE_RECOGNITION: no echo canceller needed (nothing plays while dictating).
        capture = MicCapture(appContext, MediaRecorder.AudioSource.VOICE_RECOGNITION),
        vad = LazySileroVad(appContext),
        transcribe = { pcm, sampleRate ->
            if (!online()) throw DictationUnavailableException()
            transcribeWav(Pcm.toWav(pcm, sampleRate), lang())
        },
        onText = { t -> main.post { ui.value = ui.value.copy(partial = ""); onText(t) } },
        live = ServerLiveDictation.opener(scope) { if (!online()) null else openLive(lang()) },
    )

    init {
        scope.launch { session.state.collect { s -> main.post { ui.value = s } } }
    }

    val state: StateFlow<DictationState> = ui.asStateFlow()

    fun toggle() = session.toggle()
    fun clearError() = session.clearError()

    fun close() {
        session.cancel()
        scope.launch { scope.cancel() }
    }
}
