// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.speaker

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlin.time.TimeSource

/** Turns a window of 16 kHz mono PCM into a speaker embedding. Runs OFF the audio loop (see [SpeakerGate]). */
interface SpeakerVerifier {
    /** Identifies the model: a profile made with another model is not comparable. */
    val modelId: String
    /** The model is loaded and usable; false = the gate stays out of the way. */
    val ready: Boolean
    /** Blocking, called only from the gate's worker. Null = could not compute. */
    fun embed(pcm: ShortArray): FloatArray?
}

data class SpeakerGateConfig(
    val frameMs: Int = 32,
    /** Audio the verifier sees each time (the last [windowMs] of the mic). */
    val windowMs: Int = 1024,
    /** A window is scored only if at least this much of it is voice (Silero). */
    val minVoicedMs: Int = 384,
    /** A new window is submitted at most every [stepMs] while someone speaks. */
    val stepMs: Int = 192,
    /** Score at or above this (cosine, smoothed) = the owner. */
    val acceptAt: Float = 0.45f,
    /** Score at or below this = somebody else. Between the two = unknown (today's behaviour). */
    val rejectAt: Float = 0.25f,
    /** A score older than this (audio time) is not used: the gate says unknown. */
    val maxAgeMs: Int = 640,
    /** Weight of the newest score against the previous one (1 = no smoothing). */
    val smoothing: Float = 0.5f,
    /** A turn with this much voice judged "other" and none judged "owner" is not the owner's. */
    val minOtherMs: Int = 320,
    val useForClose: Boolean = true,
    val useForBarge: Boolean = true,
    val useForDiscard: Boolean = true,
) {
    val windowFrames: Int get() = (windowMs / frameMs).coerceAtLeast(1)
    val minVoicedFrames: Int get() = (minVoicedMs / frameMs).coerceAtLeast(1)
    val stepFrames: Int get() = (stepMs / frameMs).coerceAtLeast(1)
    val maxAgeFrames: Int get() = (maxAgeMs / frameMs).coerceAtLeast(1)
    val minOtherFrames: Int get() = (minOtherMs / frameMs).coerceAtLeast(1)
}

enum class SpeakerVerdict { USER, OTHER, UNKNOWN }

/** Numbers for the test log and the latency report. Never audio, never embeddings. */
data class SpeakerGateStats(
    val windows: Int = 0,
    val verifierMicros: Long = 0,
    val maxMicros: Long = 0,
    val lastRaw: Float = 0f,
    val lastSmoothed: Float = 0f,
    val skippedBusy: Int = 0,
) {
    val meanMs: Double get() = if (windows == 0) 0.0 else verifierMicros / 1000.0 / windows
}

/** Runs jobs one at a time on a background thread; a job that arrives while another waits REPLACES it (stale audio is worthless). */
class ConflatedWorker(scope: CoroutineScope) {
    private val jobs = Channel<() -> Unit>(Channel.CONFLATED)

    init {
        scope.launch(Dispatchers.Default) { for (job in jobs) runCatching { job() } }
    }

    fun submit(job: () -> Unit) { jobs.trySend(job) }

    fun close() { jobs.close() }
}

/**
 * "Is this voice the owner?", without ever slowing the dialogue down.
 *
 * - [onFrame] is the ONLY call on the audio path: it copies a 1 KB frame into a ring
 *   buffer and, every [SpeakerGateConfig.stepMs] while someone speaks, hands a snapshot of
 *   the last ~1 s to [submit] (a conflated worker). It never waits for the verifier.
 * - The worker embeds the window, scores it against the profile and publishes
 *   `(score, audio position)`. The decision functions read the LAST published score.
 * - A missing, stale or in-between score is [SpeakerVerdict.UNKNOWN]: the callers then do
 *   exactly what they did before the gate existed. A gate that cannot decide never cuts
 *   the owner off.
 *
 * Time is counted in frames (audio time), so the logic is deterministic and testable.
 */
class SpeakerGate(
    private val config: SpeakerGateConfig,
    private val profile: SpeakerProfile,
    private val verifier: SpeakerVerifier,
    private val submit: (() -> Unit) -> Unit,
    private val log: (String) -> Unit = {},
) {
    private class Score(val smoothed: Float, val raw: Float, val endFrame: Long)

    private val ring = ArrayDeque<ShortArray>()
    private val voiced = ArrayDeque<Boolean>()
    private var frames = 0L
    private var lastSubmit = Long.MIN_VALUE / 2
    private val last = MutableStateFlow<Score?>(null)
    private val statsFlow = MutableStateFlow(SpeakerGateStats())

    private var userFrames = 0
    private var otherFrames = 0

    val stats: SpeakerGateStats get() = statsFlow.value
    val modelId: String get() = verifier.modelId

    /** The audio path. Cheap and non-blocking. */
    fun onFrame(frame: ShortArray, speech: Boolean) {
        frames++
        ring.addLast(frame.copyOf())
        voiced.addLast(speech)
        while (ring.size > config.windowFrames) { ring.removeFirst(); voiced.removeFirst() }
        if (!speech || !verifier.ready) return
        if (frames - lastSubmit < config.stepFrames) return
        if (voiced.count { it } < config.minVoicedFrames) return
        lastSubmit = frames
        val snap = ring.toList()
        val end = frames
        submit { score(snap, end) }
    }

    private fun score(window: List<ShortArray>, end: Long) {
        val pcm = ShortArray(window.sumOf { it.size })
        var o = 0
        for (f in window) { f.copyInto(pcm, o); o += f.size }
        val t0 = TimeSource.Monotonic.markNow()
        val emb = verifier.embed(pcm) ?: return
        val micros = t0.elapsedNow().inWholeMicroseconds
        val raw = profile.score(emb)
        val prev = last.value
        val smoothed = if (prev != null && end - prev.endFrame <= config.maxAgeFrames)
            config.smoothing * raw + (1 - config.smoothing) * prev.smoothed else raw
        last.value = Score(smoothed, raw, end)
        val s = statsFlow.value
        statsFlow.value = s.copy(
            windows = s.windows + 1, verifierMicros = s.verifierMicros + micros,
            maxMicros = maxOf(s.maxMicros, micros), lastRaw = raw, lastSmoothed = smoothed,
        )
    }

    /** The current verdict from the last score, if it is recent enough. */
    fun verdict(): SpeakerVerdict {
        val s = last.value ?: return SpeakerVerdict.UNKNOWN
        if (frames - s.endFrame > config.maxAgeFrames) return SpeakerVerdict.UNKNOWN
        return when {
            s.smoothed >= config.acceptAt -> SpeakerVerdict.USER
            s.smoothed <= config.rejectAt -> SpeakerVerdict.OTHER
            else -> SpeakerVerdict.UNKNOWN
        }
    }

    /** A new turn starts: forget what the previous one said about who was speaking. */
    fun beginTurn() { userFrames = 0; otherFrames = 0 }

    /**
     * End-of-turn: does this frame count as the owner speaking? [nearUser] is what the
     * level-based [io.github.enricof64.eri.shared.assist.voice.NearFieldGate] says.
     * Owner → yes even if quiet; somebody else → no (counts as silence); unknown → [nearUser].
     */
    fun frameIsUser(speech: Boolean, nearUser: Boolean): Boolean {
        if (!speech) return false
        val v = verdict()
        when (v) {
            SpeakerVerdict.USER -> userFrames++
            SpeakerVerdict.OTHER -> otherFrames++
            SpeakerVerdict.UNKNOWN -> Unit
        }
        if (!config.useForClose) return nearUser
        return when (v) {
            SpeakerVerdict.USER -> true
            SpeakerVerdict.OTHER -> false
            SpeakerVerdict.UNKNOWN -> nearUser
        }
    }

    /** False when the finished turn was clearly other people's voices only (nothing judged "owner"). */
    fun turnAccepted(): Boolean {
        if (!config.useForDiscard) return true
        return !(otherFrames >= config.minOtherFrames && userFrames == 0)
    }

    /**
     * Who spoke since [beginTurn], from the frames counted by [frameIsUser]: USER as soon as any frame was
     * judged the owner's; OTHER when enough voice was judged someone else's and none the owner's; otherwise
     * UNKNOWN (no verdict in time). Used for spoken answers to a confirmation (SPEC §82).
     */
    fun turnVerdict(): SpeakerVerdict = when {
        userFrames > 0 -> SpeakerVerdict.USER
        otherFrames >= config.minOtherFrames -> SpeakerVerdict.OTHER
        else -> SpeakerVerdict.UNKNOWN
    }

    /** Barge-in: voices judged "somebody else" never interrupt ERI; unknown passes (as before). */
    fun allowsBargeIn(): Boolean = !config.useForBarge || verdict() != SpeakerVerdict.OTHER

    fun logLine(): String =
        "voce: ${stats.windows} finestre, ${round1(stats.meanMs)} ms in media (max ${stats.maxMicros / 1000} ms), punteggio ${round2(stats.lastSmoothed.toDouble())}"

    fun reset() {
        ring.clear(); voiced.clear(); last.value = null; userFrames = 0; otherFrames = 0; lastSubmit = Long.MIN_VALUE / 2
    }
}

private fun round1(x: Double): Double = kotlin.math.round(x * 10) / 10
private fun round2(x: Double): Double = kotlin.math.round(x * 100) / 100
