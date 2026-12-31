// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.offline

import kotlin.math.sqrt

/**
 * A very cheap speech detector: frame energy against a slowly tracked noise floor. It is only a gate
 * in front of the wake-word model, so it is tuned to let too much through rather than too little. The values
 * come from an A/B on the real model with synthetic speech (`scripts/voice-eval/kws_gate_ab.py`).
 */
class EnergyVad(
    /** Never call a frame speech below this RMS (PCM16 scale), whatever the floor. */
    private val minRms: Double = 25.0,
    /** Speech = this many times the tracked noise floor (1.5 is about 3.5 dB). */
    private val ratio: Double = 1.5,
) {
    private var floor = 0.0
    private var primed = false

    fun isSpeech(frame: ShortArray): Boolean {
        if (frame.isEmpty()) return false
        var sum = 0.0
        for (s in frame) sum += s.toDouble() * s
        val rms = sqrt(sum / frame.size)
        if (!primed) { floor = rms; primed = true }
        val speech = rms > maxOf(minRms, floor * ratio)
        // The floor falls at once and rises slowly (10x slower during speech, so a sustained new noise level is
        // eventually accepted as the floor instead of keeping the gate open for ever).
        floor = if (rms < floor) 0.8 * floor + 0.2 * rms else floor + (if (speech) 0.001 else 0.01) * (rms - floor)
        return speech
    }

    fun reset() { primed = false; floor = 0.0 }
}

/**
 * Runs [inner] only while there is speech: a pre-roll ring (so the start of the keyword is not clipped)
 * is replayed when speech starts, and a hangover keeps feeding after it stops. The inner detector is
 * reset when a window opens, so it never sees a gap in its stream.
 */
class GatedWakeWord(
    private val inner: WakeWord,
    private val vad: EnergyVad = EnergyVad(),
    private val preRollMs: Int = 800,
    private val hangoverMs: Int = 1200,
) : WakeWord {
    private val ring = ArrayDeque<ShortArray>()
    private var ringMs = 0
    private var active = false
    private var hangLeftMs = 0

    /** Frames received / frames given to the model (for the battery benchmark and logs). */
    var framesIn = 0L; private set
    var framesFed = 0L; private set

    override fun isAvailable() = inner.isAvailable()

    override fun accept(frame: ShortArray): Boolean {
        framesIn++
        val ms = frame.size / 16 // 16 kHz
        val speech = vad.isSpeech(frame)
        if (active) {
            hangLeftMs = if (speech) hangoverMs else hangLeftMs - ms
            framesFed++
            val hit = inner.accept(frame)
            if (hit || hangLeftMs <= 0) closeWindow()
            return hit
        }
        if (!speech) {
            if (preRollMs > 0) {
                ring.addLast(frame.copyOf()); ringMs += ms
                while (ringMs > preRollMs && ring.size > 1) ringMs -= ring.removeFirst().size / 16
            }
            return false
        }
        active = true
        hangLeftMs = hangoverMs
        inner.reset()
        var hit = false
        for (old in ring) { framesFed++; if (inner.accept(old)) hit = true }
        ring.clear(); ringMs = 0
        framesFed++
        if (inner.accept(frame)) hit = true
        if (hit) closeWindow()
        return hit
    }

    private fun closeWindow() { active = false; hangLeftMs = 0 }

    override fun reset() {
        ring.clear(); ringMs = 0; active = false; hangLeftMs = 0
        vad.reset()
        inner.reset()
    }

    override fun release() = inner.release()
}

/** When listening is pointless and the microphone should be handed back. Pure, so it is unit-tested. */
object WakePausePolicy {
    /** [inCall]: phone or VoIP call mode. [otherRecording]: another recording (not ours) is active. */
    fun shouldPause(inCall: Boolean, otherRecording: Boolean): Boolean = inCall || otherRecording

    /**
     * Same, plus the optional «pocket pause»: [pocketPauseEnabled] is the person's setting (off by default),
     * [pocketCovered] is the debounced result of [PocketDebounce] (screen off AND proximity sensor covered).
     */
    fun shouldPause(inCall: Boolean, otherRecording: Boolean, pocketPauseEnabled: Boolean, pocketCovered: Boolean): Boolean =
        shouldPause(inCall, otherRecording) || (pocketPauseEnabled && pocketCovered)
}

/**
 * «Phone in a pocket» detector: the raw condition is [screenOff] AND [proximityCovered]. Entering the covered
 * state needs the raw condition to hold for [enterAfterMs] without a break (no flip-flop when a hand brushes the
 * sensor); leaving it is immediate (screen on or sensor free), so listening comes back at once.
 * A missing sensor reports `proximityCovered = false`, which never pauses (safe fallback).
 */
class PocketDebounce(private val enterAfterMs: Long = 2_000L) {
    private var since = -1L
    var covered: Boolean = false
        private set

    /** Feed the current raw reading with a monotonic clock; returns the debounced state. */
    fun update(nowMs: Long, screenOff: Boolean, proximityCovered: Boolean): Boolean {
        if (screenOff && proximityCovered) {
            if (since < 0) since = nowMs
            if (nowMs - since >= enterAfterMs) covered = true
        } else {
            since = -1L
            covered = false
        }
        return covered
    }

    fun reset() { since = -1L; covered = false }
}
