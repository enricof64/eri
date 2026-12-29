// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import java.io.File

/**
 * The sharpness gate of the camera: a shot whose Laplacian variance (`Sharpness` in `:core:scanengine`) is under the threshold is
 * taken again, up to [maxAttempts] times; the sharpest of the attempts is the one kept, and when none was sharp enough it is kept
 * anyway and flagged, so a low threshold costs at most a retake, never a lost page. Pure bookkeeping on files, tested on the JVM.
 */
internal class BlurGate(private val threshold: Float, private val maxAttempts: Int = 3) {
    sealed interface Verdict {
        /** Keep [file]; [blurred] is true when it never passed the gate. */
        data class Keep(val file: File, val blurred: Boolean) : Verdict

        /** Shoot again. */
        data object Retake : Verdict
    }

    private var attempts = 0
    private var best: File? = null
    private var bestVariance = -1f

    /** Judges a photo. Photos the gate gives up on are deleted here; the returned/kept one is the caller's. */
    fun offer(file: File, variance: Float): Verdict {
        attempts++
        if (variance >= threshold) { discardBest(); reset(); return Verdict.Keep(file, false) }
        val b = best
        if (b == null || variance > bestVariance) { b?.delete(); best = file; bestVariance = variance } else file.delete()
        if (attempts < maxAttempts) return Verdict.Retake
        val keep = best!!
        reset()
        return Verdict.Keep(keep, true)
    }

    /** The shoot-again path produced nothing (camera gone): the sharpest holdover, if any. */
    fun giveUp(): File? { val b = best; reset(); return b }

    private fun discardBest() { best?.delete() }
    private fun reset() { attempts = 0; best = null; bestVariance = -1f }
}
