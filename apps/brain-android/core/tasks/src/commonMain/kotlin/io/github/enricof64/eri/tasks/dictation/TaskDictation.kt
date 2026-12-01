// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.dictation

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * What only the phone can do for the quick-add orb (SPEC 441/445): record the microphone as a 16 kHz mono 16-bit WAV, the
 * format the server's speech-to-text takes. No system recogniser: the audio goes to the ERI server and nowhere else.
 * Same contract as the Note editor's tools, kept here so `:core:tasks` does not depend on another feature module.
 */
interface TaskDictationTools {
    /** True when [startRecording] / [stopRecording] work. */
    val canDictate: Boolean get() = false

    /** The phone's language («it»): the server's speech-to-text transcribes in it. */
    val language: String? get() = null

    /** Asks for the microphone if needed and starts recording; [onStarted] says whether it is recording now (false = denied or unavailable). */
    fun startRecording(onStarted: (Boolean) -> Unit) { onStarted(false) }

    /** Stops the recording: the WAV bytes, or null when there is nothing. */
    fun stopRecording(): ByteArray? = null

    /** Throws the recording away without returning it. */
    fun cancelRecording() { stopRecording() }
}

/** What the platform gives [TasksEnv][io.github.enricof64.eri.tasks.ui.TasksEnv] for the orb's dictation. */
class TaskDictationSource(
    val tools: TaskDictationTools,
    /** `POST /v1/app/transcribe`: WAV in, text out. Throws when the server cannot be reached. */
    val transcribe: suspend (wav: ByteArray, lang: String?) -> String,
    /** True when the phone knows the server is unreachable (the orb then says so instead of recording). */
    val offline: () -> Boolean = { false },
)

/** What the dictation is doing; [error] is shown once and cleared. */
data class TaskDictationUi(val phase: Phase = Phase.IDLE, val error: Error? = null) {
    enum class Phase { IDLE, RECORDING, TRANSCRIBING }
    enum class Error { MIC_DENIED, NO_SPEECH, OFFLINE, FAILED }
}

/**
 * Tap the orb to record, tap again to stop: the audio is transcribed by the server and the text is handed to [onText]
 * (the quick-add field), never sent by itself. Pure state machine over [TaskDictationTools], tested in commonTest.
 */
class TaskDictation(
    private val scope: CoroutineScope,
    private val source: TaskDictationSource,
    private val onText: (String) -> Unit,
    private val maxRecordingMs: Long = MAX_RECORDING_MS,
) {
    private val _state = MutableStateFlow(TaskDictationUi())
    val state: StateFlow<TaskDictationUi> = _state.asStateFlow()

    private var job: Job? = null
    private var limit: Job? = null

    /** Tap on the orb: start, or (while recording) stop and transcribe. A tap while transcribing does nothing. */
    fun toggle() {
        when (_state.value.phase) {
            TaskDictationUi.Phase.IDLE -> start()
            TaskDictationUi.Phase.RECORDING -> stop()
            TaskDictationUi.Phase.TRANSCRIBING -> Unit
        }
    }

    private fun start() {
        if (!source.tools.canDictate) return
        if (source.offline()) { _state.value = TaskDictationUi(error = TaskDictationUi.Error.OFFLINE); return }
        // set at once so a double tap cannot start two recordings; the platform confirms (or refuses) in a moment
        _state.value = TaskDictationUi(TaskDictationUi.Phase.RECORDING)
        source.tools.startRecording { ok ->
            if (ok) limit = scope.launch { delay(maxRecordingMs); stop() }
            else _state.value = TaskDictationUi(error = TaskDictationUi.Error.MIC_DENIED)
        }
    }

    /** Stops recording and transcribes what was said. */
    fun stop() {
        if (_state.value.phase != TaskDictationUi.Phase.RECORDING) return
        limit?.cancel()
        val wav = source.tools.stopRecording()
        if (wav == null) { _state.value = TaskDictationUi(error = TaskDictationUi.Error.NO_SPEECH); return }
        _state.value = TaskDictationUi(TaskDictationUi.Phase.TRANSCRIBING)
        job = scope.launch {
            try {
                val said = source.transcribe(wav, source.tools.language).trim()
                if (said.isBlank()) _state.value = TaskDictationUi(error = TaskDictationUi.Error.NO_SPEECH)
                else { _state.value = TaskDictationUi(); onText(said) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _state.value = TaskDictationUi(error = if (source.offline()) TaskDictationUi.Error.OFFLINE else TaskDictationUi.Error.FAILED)
            }
        }
    }

    /** The screen is leaving: drop the recording or the transcription in flight; nothing reaches the field. */
    fun cancel() {
        limit?.cancel()
        job?.cancel()
        if (_state.value.phase == TaskDictationUi.Phase.RECORDING) source.tools.cancelRecording()
        _state.value = TaskDictationUi()
    }

    fun clearError() { _state.value = _state.value.copy(error = null) }

    companion object {
        /** A WAV is 32 KB/s: a quick-add line is a few seconds; one minute is a generous ceiling. */
        const val MAX_RECORDING_MS = 60_000L

        /** The recognised [text] after what is in the field, one space between when needed. */
        fun insert(current: String, text: String): String = when {
            current.isBlank() -> text
            current.last().isWhitespace() -> current + text
            else -> "$current $text"
        }
    }
}
