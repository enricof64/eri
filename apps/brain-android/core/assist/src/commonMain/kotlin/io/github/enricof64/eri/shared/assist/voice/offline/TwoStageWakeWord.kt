// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.offline

import kotlin.time.TimeSource

/**
 * A fixed-size ring of the most recent PCM16 samples. The backing array is allocated once, so writing a frame
 * in the audio loop never allocates; only [snapshot] (called on a trigger) does.
 */
class AudioHistory(private val capacity: Int = DEFAULT_SAMPLES) {
    private val buf = ShortArray(capacity)
    private var head = 0 // next write position
    /** Samples currently held (saturates at the capacity). */
    var size = 0; private set

    init { require(capacity > 0) }

    fun write(frame: ShortArray) {
        var from = 0
        var n = frame.size
        if (n >= capacity) { from = n - capacity; n = capacity } // only the tail can survive
        val first = minOf(n, capacity - head)
        frame.copyInto(buf, head, from, from + first)
        if (n > first) frame.copyInto(buf, 0, from + first, from + n)
        head = (head + n) % capacity
        size = minOf(capacity, size + n)
    }

    /** The last [samples] samples (or fewer when not that many were written yet), oldest first. */
    fun snapshot(samples: Int = size): ShortArray {
        val n = minOf(samples.coerceAtLeast(0), size)
        val out = ShortArray(n)
        val start = (head - n + capacity) % capacity
        val first = minOf(n, capacity - start)
        buf.copyInto(out, 0, start, start + first)
        if (n > first) buf.copyInto(out, first, 0, n - first)
        return out
    }

    fun clear() { head = 0; size = 0 }

    companion object {
        /** 3 s at 16 kHz mono. */
        const val DEFAULT_SAMPLES = 16_000 * 3
    }
}

/** Why a trigger was accepted or turned down. Only these codes are ever logged: never audio, never vectors. */
enum class WakeReason { ACCEPTED, KEYWORD_WEAK, SPEAKER_OTHER, TOO_SHORT, TIMEOUT, VERIFIER_ERROR }

data class WakeVerdict(val accepted: Boolean, val reason: WakeReason)

/** Second stage: looks at the recent audio after the first stage fired and says whether to wake. */
fun interface WakeVerifier {
    fun verify(pcm: ShortArray): WakeVerdict
}

/** The verifier of this first step: accepts every trigger, so behaviour is unchanged. */
object AcceptAllWakeVerifier : WakeVerifier {
    override fun verify(pcm: ShortArray) = WakeVerdict(true, WakeReason.ACCEPTED)
}

/**
 * Wraps a [WakeWord] (the first, permissive stage) and keeps a short history of the audio it saw. On a trigger
 * the [verifier] gets that history; the trigger only counts when it accepts. Counters and one log line per
 * trigger (reason code and timing, no audio) make the second stage measurable.
 *
 * A verifier that throws is treated as "accept" (fail-open), so a broken second stage never silences the wake word.
 */
class TwoStageWakeWord(
    private val inner: WakeWord,
    private val verifier: WakeVerifier = AcceptAllWakeVerifier,
    private val history: AudioHistory = AudioHistory(),
    private val log: (String) -> Unit = {},
) : WakeWord {
    /** Triggers from the first stage. */
    var triggers = 0L; private set
    /** Triggers the second stage let through. */
    var accepted = 0L; private set
    /** Total and worst verification time, in microseconds. */
    var verifyMicrosTotal = 0L; private set
    var verifyMicrosMax = 0L; private set
    private val rejected = HashMap<WakeReason, Long>()

    fun rejectedCount(reason: WakeReason): Long = rejected[reason] ?: 0L

    override fun isAvailable() = inner.isAvailable()

    override fun accept(frame: ShortArray): Boolean {
        history.write(frame)
        if (!inner.accept(frame)) return false
        triggers++
        val t0 = TimeSource.Monotonic.markNow()
        val verdict = try {
            verifier.verify(history.snapshot())
        } catch (e: Exception) {
            WakeVerdict(true, WakeReason.VERIFIER_ERROR)
        }
        val us = t0.elapsedNow().inWholeMicroseconds
        verifyMicrosTotal += us
        if (us > verifyMicrosMax) verifyMicrosMax = us
        if (verdict.accepted) accepted++ else rejected[verdict.reason] = rejectedCount(verdict.reason) + 1
        log("wake two-stage: trigger=$triggers accepted=$accepted reason=${verdict.reason} verify_us=$us history_ms=${history.size / 16}")
        if (!verdict.accepted) history.clear() // a turned-down trigger must not be judged again from the same audio
        return verdict.accepted
    }

    override fun reset() {
        history.clear()
        inner.reset()
    }

    override fun release() = inner.release()
}
