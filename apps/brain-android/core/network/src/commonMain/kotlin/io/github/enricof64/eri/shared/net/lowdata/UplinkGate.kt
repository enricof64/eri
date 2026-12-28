// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net.lowdata

import kotlin.math.log10
import kotlin.math.sqrt

/**
 * Client-side DTX for the low-data uplink (SPEC 1004.2): inside a turn, 60 ms chunks that are silent are not sent, except about
 * 200 ms after the last sound (the hang-over, so word endings are never clipped). The server decodes what arrives and joins it, so
 * the omitted silence only shortens the pauses. [reset] at the start of every turn: its first chunks always pass.
 */
class UplinkGate(private val hangoverChunks: Int = 4, private val thresholdDb: Double = -55.0) {
    private var left = hangoverChunks

    fun reset() { left = hangoverChunks }

    /** True when this chunk (PCM16 samples) is sent. */
    fun accept(chunk: ShortArray): Boolean {
        if (chunk.isEmpty()) return false
        if (levelDb(chunk) > thresholdDb) { left = hangoverChunks; return true }
        if (left > 0) { left--; return true }
        return false
    }

    companion object {
        fun levelDb(s: ShortArray): Double {
            var sum = 0.0
            for (x in s) sum += x.toDouble() * x
            val rms = sqrt(sum / s.size) / 32768.0
            return if (rms <= 1e-9) -120.0 else 20 * log10(rms)
        }
    }
}
