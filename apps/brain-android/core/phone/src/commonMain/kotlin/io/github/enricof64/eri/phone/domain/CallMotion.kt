// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone.domain

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.sin

/**
 * p2.8 (SPEC §189.30): the motion rules of the call screens, pure so they are unit-tested.
 * The screens only render them, and with «Rimuovi animazioni» on (animator scale 0) they use
 * none of the moving parts: the orb stands still and the swipe still works, without springs.
 */
object RingPulse {
    /** One ring cycle: «drin-drin», then a pause — the rhythm of a ringing phone. */
    const val CYCLE_MS = 2_000L
    private const val BEAT_MS = 400L
    private const val SECOND_AT_MS = 520L

    /** 0..1: how much the incoming-call orb swells at [ms] since the ringing started. */
    fun at(ms: Long): Float {
        val t = ((ms % CYCLE_MS) + CYCLE_MS) % CYCLE_MS
        val local = when {
            t < BEAT_MS -> t
            t in SECOND_AT_MS until SECOND_AT_MS + BEAT_MS -> t - SECOND_AT_MS
            else -> return 0f
        }
        return sin(PI * local / BEAT_MS).toFloat().coerceIn(0f, 1f)
    }
}

/** Swipe to answer: the thumb travels -1 (decline) .. +1 (answer) of its track. */
object SwipeAnswer {
    const val THRESHOLD = 0.6f

    enum class Outcome { NONE, ANSWER, DECLINE }

    fun outcome(fraction: Float): Outcome = when {
        fraction >= THRESHOLD -> Outcome.ANSWER
        fraction <= -THRESHOLD -> Outcome.DECLINE
        else -> Outcome.NONE
    }

    /** The thumb just crossed a threshold, either way: one haptic tick (never a buzz per pixel). */
    fun crossed(before: Float, after: Float): Boolean = outcome(before) != outcome(after)

    /** Drag in px → fraction of a track of [halfWidthPx] each side, clamped. */
    fun fraction(offsetPx: Float, halfWidthPx: Float): Float =
        if (halfWidthPx <= 0f) 0f else (offsetPx / halfWidthPx).coerceIn(-1f, 1f)

    /** How far toward the colour of the action the track tints (0 at rest, 1 at the threshold). */
    fun tint(fraction: Float): Float = (abs(fraction) / THRESHOLD).coerceIn(0f, 1f)
}
