// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/** Where a dictation is. The composer's mic button and level meter are a function of it. */
enum class DictationPhase { IDLE, RECORDING, TRANSCRIBING }

/** Why a dictation ended without text. */
enum class DictationError {
    /** Nobody spoke before the start timeout (or the user stopped before speaking). */
    NO_SPEECH,
    /** The microphone could not be opened (permission, busy). */
    MIC,
    /** No speech-to-text reachable: offline and none on the phone. */
    OFFLINE,
    /** The speech-to-text failed. */
    FAILED,
}

data class DictationState(
    val phase: DictationPhase = DictationPhase.IDLE,
    /** Microphone level 0..1 for the live meter. */
    val level: Float = 0f,
    /** The VAD heard speech in this recording. */
    val heardSpeech: Boolean = false,
    val elapsedMs: Long = 0,
    val error: DictationError? = null,
    /**
     * SPEC §91: what was understood so far, TENTATIVE (shown muted, never put
     * in the field). Lives while recording and transcribing; the final text
     * replaces it in one step ([DictationSession] clears it when it calls onText).
     */
    val partial: String = "",
)

data class DictationConfig(
    val frameMs: Int = 32,
    /** Voice needed to count as "the user started". */
    val speechStartMs: Int = 96,
    /** Nobody speaks for this long after the tap: give up. */
    val startTimeoutMs: Long = 8_000,
    /**
     * Silence after speech that ends the dictation by itself. Longer than the
     * voice Assist's 640 ms: dictating, people pause to think mid-sentence.
     */
    val endSilenceMs: Int = 1_800,
    /** Hard cap of one dictation. */
    val maxMs: Int = 120_000,
    /** Silence kept before the first detected speech, so the first syllable is not cut. */
    val preRollMs: Int = 480,
    /** At most one partial on screen per this many ms (the server sends ~1/s; this is the UI's guard). */
    val partialMinIntervalMs: Long = 400,
    /** How long the live stream may take for its final before the fallback transcribes the audio. */
    val liveFinalTimeoutMs: Long = 10_000,
)

/**
 * SPEC §91: one dictation streamed while it is spoken. The session sends the
 * same audio it keeps for [DictationSession]'s fallback (one microphone, two
 * consumers) and asks for the final at the end.
 */
interface LiveDictation {
    /** PCM16 mono at the capture's rate, in order, starting with the pre-roll of the first speech. */
    suspend fun send(pcm: ShortArray)

    /** No more audio: the final text. Throws if the stream broke; the session then falls back. */
    suspend fun finish(): String

    /** Drop it (cancelled, or the fallback took over). Never throws. */
    fun cancel()
}

/** Opens a [LiveDictation] (null = not now: offline, private, old server); partials go to the callback. */
typealias LiveDictationOpener = suspend (sampleRate: Int, onPartial: (String) -> Unit) -> LiveDictation?

/** Which text a dictation ends with (SPEC §91). Pure, so the order is tested once. */
object DictationMerge {
    /**
     * The live stream's final wins (the server's whole-utterance STT); else
     * the fallback (server POST or on-device); else the last partial, so what
     * was already on screen is never lost; else null (error).
     */
    fun final(live: String?, fallback: String?, lastPartial: String): String? =
        live ?: fallback ?: lastPartial.trim().takeIf { it.isNotEmpty() }
}

/** The text could not be produced because no speech-to-text is reachable (offline). */
class DictationUnavailableException(message: String = "speech-to-text not available offline") : Exception(message)

/**
 * One dictation into a text field: record with the VAD (auto-stop after a
 * pause, or [stop] on tap), then hand the audio to [transcribe] and the text to
 * [onText]. Platform-free like [AssistVoiceSession]: the phone gives the
 * [AudioCapture] and the [VoiceActivityDetector]; [transcribe] is the
 * server's STT (or the phone's offline).
 *
 * CONCURRENCY: [scope] must be single-threaded (Android:
 * `Dispatchers.Default.limitedParallelism(1)`; tests: `runTest`), like the
 * voice session; the public methods only enqueue work there.
 */
class DictationSession(
    private val scope: CoroutineScope,
    private val capture: AudioCapture,
    private val vad: VoiceActivityDetector,
    /** PCM16 mono at the capture's rate → text. Throws [DictationUnavailableException] when offline with nothing local. */
    private val transcribe: suspend (pcm: ShortArray, sampleRate: Int) -> String,
    private val onText: (String) -> Unit,
    private val config: DictationConfig = DictationConfig(),
    /** The microphone opens/closes (the platform may route audio or keep the screen on). */
    private val onMicActive: (Boolean) -> Unit = {},
    private val log: (String) -> Unit = {},
    /** SPEC §91: live partials; null = text only at the end, as before. */
    private val live: LiveDictationOpener? = null,
) {
    private val _state = MutableStateFlow(DictationState())
    val state: StateFlow<DictationState> = _state.asStateFlow()

    private val endpointer = Endpointer(
        EndpointerConfig(
            frameMs = config.frameMs,
            speechStartMs = config.speechStartMs,
            endSilenceMs = config.endSilenceMs,
            maxUtteranceMs = config.maxMs,
            preRollMs = config.preRollMs,
        ),
    )
    private var micJob: Job? = null
    private var work: Job? = null
    private val frames = ArrayList<ShortArray>()
    /** Index in [frames] where the kept audio starts (pre-roll before the first speech). */
    private var keepFrom = 0
    private var started = false
    private var generation = 0

    // SPEC §91, the live stream of this dictation
    private var liveOut: Channel<ShortArray>? = null
    private var liveJob: Job? = null
    private var liveStream: LiveDictation? = null
    private var liveBroken = false
    private var liveStarted = false
    private var lastPartial = ""
    private var pendingPartial: String? = null
    private var partialJob: Job? = null

    /** Tap on the mic: start, or (while recording) stop and transcribe. */
    fun toggle() = post {
        when (_state.value.phase) {
            DictationPhase.IDLE -> begin()
            DictationPhase.RECORDING -> finish(byUser = true)
            DictationPhase.TRANSCRIBING -> Unit
        }
    }

    fun start() = post { if (_state.value.phase == DictationPhase.IDLE) begin() }

    /** Stop recording now and transcribe what was said. */
    fun stop() = post { if (_state.value.phase == DictationPhase.RECORDING) finish(byUser = true) }

    /** Drop everything (screen left): no transcription, no text. */
    fun cancel() = post {
        generation++
        closeMic()
        work?.cancel()
        work = null
        frames.clear()
        dropLive()
        _state.value = DictationState()
    }

    /** The error was shown: back to a clean idle state. */
    fun clearError() = post { _state.update { it.copy(error = null) } }

    private fun begin() {
        generation++
        frames.clear(); keepFrom = 0; started = false
        endpointer.arm(config.startTimeoutMs)
        _state.value = DictationState(phase = DictationPhase.RECORDING)
        onMicActive(true)
        val gen = generation
        openLive(gen)
        micJob = scope.launch {
            try {
                capture.frames().collect { if (gen == generation) onFrame(it) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("dictation mic: ${e.message}")
                if (gen == generation) {
                    micJob = null
                    onMicActive(false)
                    frames.clear()
                    dropLive()
                    _state.value = DictationState(error = DictationError.MIC)
                }
            }
        }
    }

    private fun onFrame(frame: ShortArray) {
        if (_state.value.phase != DictationPhase.RECORDING) return
        val speech = vad.isSpeech(frame)
        frames += frame
        if (!started) {
            // only the pre-roll is kept before the first speech
            val pre = (config.preRollMs / config.frameMs).coerceAtLeast(1)
            keepFrom = maxOf(0, frames.size - pre)
        }
        _state.update {
            it.copy(level = Pcm.level(frame), heardSpeech = it.heardSpeech || speech, elapsedMs = frames.size.toLong() * config.frameMs)
        }
        val event = endpointer.onFrame(speech)
        if (event == EndpointEvent.SPEECH_START) started = true
        feedLive(frame)
        when (event) {
            EndpointEvent.SPEECH_START, EndpointEvent.NONE -> Unit
            EndpointEvent.SPEECH_END, EndpointEvent.MAX_LENGTH -> finish(byUser = false)
            EndpointEvent.NO_SPEECH_TIMEOUT -> {
                closeMic()
                frames.clear()
                dropLive()
                _state.value = DictationState(error = DictationError.NO_SPEECH)
            }
        }
    }

    // ── SPEC §91: live partials ──────────────────────────────────────────────

    /** Opens the stream in the background; frames queue in [liveOut] until it is up. */
    private fun openLive(gen: Int) {
        val opener = live ?: return
        val out = Channel<ShortArray>(Channel.UNLIMITED)
        liveOut = out; liveBroken = false; liveStarted = false; liveStream = null
        lastPartial = ""; pendingPartial = null
        liveJob = scope.launch {
            val s = try {
                opener(capture.sampleRate) { text -> scope.launch { onPartial(gen, text) } }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("dictation live: not available (${e.message})")
                null
            }
            if (s == null || gen != generation) {
                s?.cancel()
                if (gen == generation) liveBroken = true
                return@launch
            }
            liveStream = s
            try {
                for (f in out) s.send(f)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("dictation live: stream broke (${e.message})")
                if (gen == generation) liveBroken = true
            }
        }
    }

    /** Sends what the fallback would transcribe: nothing before the speech, then the pre-roll and every frame. */
    private fun feedLive(frame: ShortArray) {
        val out = liveOut ?: return
        if (!started || liveBroken) return
        if (!liveStarted) {
            liveStarted = true
            for (i in keepFrom until frames.size) out.trySend(frames[i])
        } else {
            out.trySend(frame)
        }
    }

    /** Throttled (leading + trailing): the field changes at most every [DictationConfig.partialMinIntervalMs]. */
    private fun onPartial(gen: Int, text: String) {
        if (gen != generation || _state.value.phase == DictationPhase.IDLE) return
        val t = text.trim()
        if (t.isEmpty()) return
        lastPartial = t
        pendingPartial = t
        if (partialJob != null) return
        partialJob = scope.launch {
            while (true) {
                val next = pendingPartial ?: break
                pendingPartial = null
                if (gen != generation || _state.value.phase == DictationPhase.IDLE) break
                if (next != _state.value.partial) _state.update { it.copy(partial = next) }
                delay(config.partialMinIntervalMs)
            }
            partialJob = null
        }
    }

    private fun dropLive() {
        liveOut?.close()
        liveOut = null
        liveJob?.cancel()
        liveJob = null
        liveStream?.cancel()
        liveStream = null
        partialJob?.cancel()
        partialJob = null
        pendingPartial = null
        lastPartial = ""
    }

    /** The live stream's final, or null (none, broke, or too slow): the fallback transcribes then. */
    private suspend fun liveFinal(): String? {
        val job = liveJob ?: return null
        liveOut?.close()            // the sender drains what is queued, then stops
        if (liveBroken) return null
        return withTimeoutOrNull(config.liveFinalTimeoutMs) {
            job.join()
            val s = liveStream
            if (s == null || liveBroken) return@withTimeoutOrNull null
            try {
                s.finish()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("dictation live: no final (${e.message})")
                null
            }
        }.also { if (it == null) log("dictation live: falling back to the recorded audio") }
    }

    private fun finish(byUser: Boolean) {
        closeMic()
        // stopped before any voice: nothing to transcribe
        if (!_state.value.heardSpeech || frames.isEmpty()) {
            frames.clear()
            dropLive()
            _state.value = DictationState(error = DictationError.NO_SPEECH)
            return
        }
        val kept = frames.subList(if (started) keepFrom else 0, frames.size)
        val pcm = ShortArray(kept.sumOf { it.size })
        var o = 0
        for (f in kept) { f.copyInto(pcm, o); o += f.size }
        frames.clear()
        _state.update { it.copy(phase = DictationPhase.TRANSCRIBING, level = 0f) }
        val gen = generation
        log("dictation: ${pcm.size * 1000L / capture.sampleRate} ms of audio (${if (byUser) "tap" else "pause"})")
        work = scope.launch {
            val viaLive = if (started) liveFinal() else null
            var failure: Exception? = null
            val fallback = if (viaLive != null) null else try {
                transcribe(pcm, capture.sampleRate)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log("dictation stt: ${e.message}")
                failure = e
                null
            }
            if (gen != generation) return@launch
            work = null
            val kept = lastPartial
            dropLive()
            // a failed fallback keeps the live text already on screen (SPEC §91: nothing lost)
            val text = DictationMerge.final(viaLive, fallback, if (failure != null) kept else "")
            when {
                text == null -> _state.value = DictationState(
                    error = if (failure is DictationUnavailableException) DictationError.OFFLINE else DictationError.FAILED,
                )
                text.trim().isEmpty() -> _state.value = DictationState(error = DictationError.NO_SPEECH)
                else -> {
                    if (failure != null) log("dictation: kept the live text, no final reachable")
                    // final first, then the partial goes: the field never shows both or neither
                    onText(text.trim())
                    _state.value = DictationState()
                }
            }
        }
    }

    private fun closeMic() {
        micJob?.let {
            it.cancel()
            micJob = null
            onMicActive(false)
        }
    }

    private fun post(block: suspend () -> Unit) {
        scope.launch { block() }
    }

    companion object {
        /** Appends dictated [text] to what is already in the field, with one space between. */
        fun insert(current: String, text: String): String {
            val t = text.trim()
            if (t.isEmpty()) return current
            if (current.isBlank()) return t
            return if (current.endsWith(" ") || current.endsWith("\n")) current + t else "$current $t"
        }
    }
}
