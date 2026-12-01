// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

/** Below this much recorded time, the trash button discards at once; from it on, the owner is asked
 * to confirm first (SPEC 430.2): a slip of the thumb must not destroy a note he spoke for a while. */
internal const val DISCARD_CONFIRM_THRESHOLD_MILLIS = 2_000L

/** `true` when discarding a recording of [elapsedMillis] active time should ask first. */
internal fun needsDiscardConfirmation(elapsedMillis: Long): Boolean = elapsedMillis >= DISCARD_CONFIRM_THRESHOLD_MILLIS

/**
 * The rolling level history drawn as live dots/bars while recording (and kept as the frozen
 * waveform while paused). Plain Kotlin, no Android types, so it is unit-tested directly.
 * Holds at most [capacity] values in `0f..1f`, oldest first; older ones fall off the front.
 */
internal class LevelHistory(private val capacity: Int) {
    init { require(capacity > 0) { "capacity must be positive" } }

    private val values = ArrayDeque<Float>(capacity)

    val size: Int get() = values.size

    fun add(level: Float) {
        if (values.size == capacity) values.removeFirst()
        values.addLast(level.coerceIn(0f, 1f))
    }

    fun clear() = values.clear()

    /** Exactly [capacity] values, oldest first; missing leading slots are filled with [floor]
     * so a young recording draws its bars on the right, like a scrolling meter. */
    fun snapshot(floor: Float = 0.05f): FloatArray {
        val out = FloatArray(capacity) { floor }
        val offset = capacity - values.size
        values.forEachIndexed { i, v -> out[offset + i] = v }
        return out
    }
}
