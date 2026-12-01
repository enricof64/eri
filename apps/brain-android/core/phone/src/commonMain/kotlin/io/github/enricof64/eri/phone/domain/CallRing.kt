// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import kotlin.math.max

/**
 * p2.9 (SPEC §189.32): the orb's identity moves to a RING around the contact's photo, and the
 * ring says the call's state:
 * - [SEEKING]: dialling or ringing, an arc that sweeps around;
 * - [LIVE]: answered (a short pop), then breathing with the voices;
 * - [HELD]: on hold, still and dimmed;
 * - [FAILED]: busy, unreachable, refused by the network: red;
 * - [ENDED]: hung up normally: fades out.
 */
enum class RingState { SEEKING, LIVE, HELD, FAILED, ENDED }

object CallRing {
    // android.telecom.DisconnectCause codes (stable public constants)
    private const val ERROR = 1
    private const val BUSY = 7
    private const val RESTRICTED = 8
    private const val OTHER = 9

    fun state(phase: CallPhase, disconnectCode: Int = -1): RingState = when (phase) {
        CallPhase.DIALING, CallPhase.INCOMING -> RingState.SEEKING
        CallPhase.ACTIVE -> RingState.LIVE
        CallPhase.HOLD -> RingState.HELD
        CallPhase.ENDED -> if (failed(disconnectCode)) RingState.FAILED else RingState.ENDED
    }

    /** Busy, error, restricted, «other» (the network's «unreachable»): the call did not happen. */
    fun failed(code: Int): Boolean = code == ERROR || code == BUSY || code == RESTRICTED || code == OTHER

    /** The ring's breath while LIVE: thicker and brighter with whoever speaks, never still. */
    fun breath(l: TalkLevels): Float = (0.15f + 0.85f * max(l.you, l.them)).coerceIn(0f, 1f)
}

/**
 * p2.9 (SPEC §189.32): one voice channel's level, calibrated for the waves. The two directions of
 * a call reach the shell at very different loudness (the downlink is often 15–25 dB below the
 * own microphone), so raw dBFS left the other side's bars flat. Per channel:
 * - a NOISE FLOOR that follows the quietest level slowly (rises 0.02/s, falls at once);
 * - a PEAK that follows speech fast (attack) and lets go slowly (decay over ~3 s);
 * - the level normalised between the two, and a minimum visible height while the channel has
 *   speech (a VAD: above the floor by [VAD_MARGIN] for a few frames), so a quiet voice still shows.
 * Pure, fed ~16 times a second.
 */
class LevelCalibrator {
    private var floor = 1f
    private var peak = 0f
    private var above = 0
    private var seen = false

    /** [raw] 0..1 (AudioLevel), [dt] seconds since the last sample → 0..1 for the bars. */
    fun feed(raw: Float, dt: Float): Float {
        val x = raw.coerceIn(0f, 1f)
        if (!seen) { floor = x; peak = x + MIN_SPAN; seen = true }
        floor = if (x < floor) x else minOf(x, floor + FLOOR_RISE * dt)
        peak = if (x > peak) peak + (x - peak) * ATTACK else maxOf(floor + MIN_SPAN, peak - (peak - floor) * DECAY * dt)
        above = if (x > floor + VAD_MARGIN) above + 1 else 0
        val norm = ((x - floor) / maxOf(MIN_SPAN, peak - floor)).coerceIn(0f, 1f)
        return if (speaking) maxOf(norm, MIN_SPEECH) else norm * 0.5f
    }

    /** The channel has speech now (VAD). */
    val speaking: Boolean get() = above >= VAD_FRAMES

    companion object {
        const val FLOOR_RISE = 0.02f
        const val ATTACK = 0.6f
        const val DECAY = 0.35f
        const val MIN_SPAN = 0.12f
        const val VAD_MARGIN = 0.08f
        const val VAD_FRAMES = 2
        const val MIN_SPEECH = 0.28f
    }
}

/** Both channels of a call, calibrated independently. */
class TalkCalibration {
    private val you = LevelCalibrator()
    private val them = LevelCalibrator()
    fun feed(l: TalkLevels, dt: Float): TalkLevels = TalkLevels(you.feed(l.you, dt), them.feed(l.them, dt))
}
