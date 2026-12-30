// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

/** What the capture screen tells the person. One line at a time; the order of the enum is the order of importance. */
enum class ScanHint { MORE_LIGHT, FIND, SHOW_CORNERS, HOLD_STEADY, HOLD_STILL_AUTO, FOUND }

/**
 * Pure rules for the live guidance line of the camera screen. Inputs come from the analysed preview frame: how bright it is, the
 * outline of the sheet the detector found (or null), and how far that outline moved since the previous frame.
 */
object ScanGuidance {
    /** Mean luma (0..255) below which the frame is too dark to scan; it must climb above [LIGHT_OK] before the warning goes away (no flicker). */
    const val LIGHT_LOW = 55
    const val LIGHT_OK = 70

    /** A corner this close (fraction of the frame) to the frame's edge means the sheet is probably cut off. */
    const val EDGE_MARGIN = 0.006

    /** Outline movement between two frames (fraction of the frame) that counts as "not steady". */
    const val MOVING = 0.02

    /** [wasLow] is the previous verdict of this function for light, for the hysteresis. */
    fun tooDark(meanLuma: Int?, wasLow: Boolean): Boolean = when {
        meanLuma == null -> wasLow
        wasLow -> meanLuma < LIGHT_OK
        else -> meanLuma < LIGHT_LOW
    }

    /** Number of corners of [q] touching the frame's edge. */
    fun cornersAtEdge(q: Quad): Int = q.points.count { it.x <= EDGE_MARGIN || it.x >= 1 - EDGE_MARGIN || it.y <= EDGE_MARGIN || it.y >= 1 - EDGE_MARGIN }

    fun hint(dark: Boolean, quad: Quad?, shift: Double, autoShutter: Boolean): ScanHint = when {
        dark -> ScanHint.MORE_LIGHT
        quad == null -> ScanHint.FIND
        cornersAtEdge(quad) > 0 -> ScanHint.SHOW_CORNERS
        shift > MOVING -> ScanHint.HOLD_STEADY
        autoShutter -> ScanHint.HOLD_STILL_AUTO
        else -> ScanHint.FOUND
    }

    /** Mean luma of a [width] x [height] frame sampled on a coarse grid (about [samples] x [samples] points); [argbAt] reads one pixel. 0..255. */
    fun meanLuma(width: Int, height: Int, samples: Int = 24, argbAt: (Int, Int) -> Int): Int {
        if (width <= 0 || height <= 0) return 0
        var sum = 0L; var n = 0
        for (j in 0 until samples) {
            val y = ((j + 0.5) * height / samples).toInt().coerceIn(0, height - 1)
            for (i in 0 until samples) {
                val x = ((i + 0.5) * width / samples).toInt().coerceIn(0, width - 1)
                sum += luma(argbAt(x, y)); n++
            }
        }
        return (sum / n).toInt()
    }
}

/**
 * Keeps the guidance line from flickering: a new hint is shown only after it has been the answer for [holdFrames] frames in a row
 * (about half a second at one analysed frame per 160 ms). Normal hand shake would otherwise flip "Sheet found" and "Hold steady" every
 * frame, and a screen reader would read out every flip. The very first hint is shown at once.
 */
class HintDebouncer(private val holdFrames: Int = 3) {
    private var shown: ScanHint? = null
    private var candidate: ScanHint? = null
    private var count = 0

    fun update(hint: ScanHint): ScanHint {
        val cur = shown
        if (cur == null) { shown = hint; return hint }
        if (hint == cur) { candidate = null; count = 0; return cur }
        if (hint == candidate) count++ else { candidate = hint; count = 1 }
        if (count >= holdFrames) { shown = hint; candidate = null; count = 0 }
        return shown ?: hint
    }
}
